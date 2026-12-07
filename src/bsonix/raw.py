from __future__ import annotations

import datetime
import enum
import json
import keyword
import sys
import types
import typing
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, Literal, NotRequired, Required, TypedDict, cast, get_args, get_origin

from bson import ObjectId

from .model import Model
from .versioning import VERSION_KEY

if TYPE_CHECKING:
    from collections.abc import Callable

# The stored shape of a model as a TypedDict: what `raw()` reads, what the contracts codegen turns into TypeScript.
# Type checkers can't see a TypedDict built at runtime, so `bsonix raw` writes them out as source too.


def _meta(model: type[Model], name: str, default: object) -> object:
    # A variant of a polymorphic collection inherits its base's `Meta` (for indexes), but its shape is its own:
    # only what its own `Meta` sets counts.
    if model.__bsonix_tag__ is None:
        return getattr(getattr(model, "Meta", None), name, default)
    for klass in model.__mro__:
        if klass.__dict__.get("__bsonix_tag__") is None and klass is not model:
            break
        meta = klass.__dict__.get("Meta")
        if meta is not None and name in vars(meta):
            return cast("object", vars(meta)[name])
    return default


def raw_name(model: type[Model]) -> str:
    """`Meta.raw_name`, else `<Model>Raw`."""
    name = _meta(model, "raw_name", None)
    return name if isinstance(name, str) else f"{model.__name__}Raw"


def _raw_module(model: type[Model]) -> str | None:
    # `Meta.raw_module`: the shape is declared in that module already (shared with hand-written TypedDicts while a
    # codebase migrates), so generated modules import it instead of declaring a second one.
    module = _meta(model, "raw_module", None)
    return module if isinstance(module, str) else None


def _raw_total(model: type[Model]) -> bool:
    # `Meta.raw_total = False` makes every key optional, for shapes that projections cut down.
    total = _meta(model, "raw_total", True)
    return total is not False


def raw_fields(model: type[Model]) -> list[tuple[str, object, bool]]:
    """(stored key, field type, required) per field. A field with a default may be missing from stored documents
    (older ones, or written by something else), so only fields without one are required."""
    model.__bsonix_resolve__()
    hints = typing.get_type_hints(model, include_extras=True)
    total = _raw_total(model)
    out: list[tuple[str, object, bool]] = []
    for attr, f in model.__bsonix_fields__.items():
        value_type: object = get_args(hints[attr])[0]
        if f.info.omit_none:
            value_type = _without_none(value_type)
        required = f.info.required if f.info.required is not None else total and not f.info.has_default
        out.append((f.key, value_type, required))
    if model.__bsonix_version__:
        out.append((VERSION_KEY, int, False))
    if (tag_field := model.__bsonix_tag_field__) is not None:
        # A variant always stores its own tag; the base any of them.
        tag = model.__bsonix_tag__
        declared = any(entry[0] == tag_field for entry in out)
        if tag is not None:
            out = [entry for entry in out if entry[0] != tag_field]
            out.append((tag_field, Literal[tag], True))
        elif not declared:
            out.append((tag_field, str, True))
    return out


def _without_none(tp: object) -> object:
    # `X | None` with `omit_none`: stored as X or not at all.
    if get_origin(tp) in (typing.Union, types.UnionType):
        rest = [arg for arg in get_args(tp) if arg is not type(None)]
        return rest[0] if len(rest) == 1 else typing.Union[tuple(rest)]  # noqa: UP007
    return tp


_cache: dict[type[Model], type] = {}
_building: set[type[Model]] = set()
# Where forward references of recursive shapes resolve: every built TypedDict is set here under its name.
_SHAPES = types.ModuleType("bsonix._shapes")
sys.modules[_SHAPES.__name__] = _SHAPES


def raw_type(model: type[Model]) -> type:
    """The model's stored shape as a runtime TypedDict, named by `raw_name`."""
    cached = _cache.get(model)
    if cached is not None:
        return cached
    if model in _building:
        # A model that contains itself (`children: list[Component]`): refer to the shape by name.
        return cast("type", typing.ForwardRef(raw_name(model), module=_SHAPES.__name__))
    _building.add(model)
    try:
        annotations: dict[str, object] = {}
        for key, tp, required in raw_fields(model):
            stored = stored_type(tp)
            annotations[key] = Required[stored] if required else NotRequired[stored]
    finally:
        _building.discard(model)
    built = cast("type", TypedDict(raw_name(model), annotations))  # type: ignore[operator]  # pyright: ignore[reportArgumentType]
    built.__module__ = model.__module__
    setattr(_SHAPES, raw_name(model), built)
    _cache[model] = built
    return built


def stored_type(tp: object) -> object:
    """The type of `tp` as stored: enums become literals of their values, embedded models their raw TypedDict."""
    unchanged = tp
    origin = get_origin(tp)
    args = get_args(tp)
    if origin is typing.Annotated:
        return stored_type(args[0])
    if isinstance(tp, type) and issubclass(tp, enum.Enum):
        return Literal[tuple(member.value for member in tp)]
    if isinstance(tp, type) and issubclass(tp, Model):
        return raw_type(tp)
    if origin in (typing.Union, types.UnionType):
        return typing.Union[tuple(stored_type(arg) for arg in args)]  # noqa: UP007
    # Rebuilt from the origin at runtime; the result is only ever inspected, never used as an annotation.
    generic: Any = origin
    if origin is list and args:
        return generic[stored_type(args[0])]
    if origin is dict and len(args) == 2:
        return generic[args[0], stored_type(args[1])]
    return unchanged


# Rendering the TypedDicts as Python source.


def render_raw_module(models: Iterable[type[Model]]) -> str:
    """Python source declaring the raw TypedDict of every model (and of the embedded models they use)."""
    ordered: list[type[Model]] = []
    _collect(models, ordered)
    imports: set[str] = {"from typing import TypedDict"}
    blocks: list[str] = []
    _declared.clear()
    for model in ordered:
        if (module := _raw_module(model)) is not None:
            imports.add(f"from {module} import {raw_name(model)}")
        else:
            blocks.append(_render_class(model, imports))
        _declared.add(raw_name(model))
    header = [
        "# Generated by `bsonix raw`: the stored shape of each model. Don't edit; regenerate when the models change.",
        # No `from __future__ import annotations`: TypedDict only sees `NotRequired` in evaluated annotations.
        *_merge_imports(imports),
    ]
    return "\n".join(header) + "\n\n\n" + "\n\n\n".join(blocks) + "\n"


def _merge_imports(imports: set[str]) -> list[str]:
    plain = sorted(line for line in imports if line.startswith("import "))
    names: dict[str, set[str]] = {}
    for line in imports:
        if line.startswith("from "):
            module, _, name = line.removeprefix("from ").partition(" import ")
            names.setdefault(module, set()).add(name)
    froms = [f"from {module} import {', '.join(sorted(names[module]))}" for module in sorted(names)]
    # isort order: standard library first, then bson.
    return (
        plain
        + [line for line in froms if not line.startswith("from bson")]
        + (
            ["", *[line for line in froms if line.startswith("from bson")]]
            if any(line.startswith("from bson") for line in froms)
            else []
        )
    )


def _literal(value: object) -> str:
    # Double quotes, as formatters write them.
    return json.dumps(value) if isinstance(value, str) else repr(value)


def _collect(
    models: Iterable[type[Model]], ordered: list[type[Model]], visiting: set[type[Model]] | None = None
) -> None:
    # Embedded models first: the annotations are evaluated, so a name must be declared before its use.
    visiting = set() if visiting is None else visiting
    for model in models:
        if model in ordered or model in visiting:
            continue
        visiting.add(model)
        if _raw_module(model) is None:
            _collect(_embedded(model), ordered, visiting)
        if model not in ordered:
            ordered.append(model)


def _embedded(model: type[Model]) -> list[type[Model]]:
    found: list[type[Model]] = []

    def visit(tp: object) -> None:
        if isinstance(tp, type) and issubclass(tp, Model):
            found.append(tp)
        for arg in get_args(tp):
            visit(arg)

    for _, tp, _ in raw_fields(model):
        visit(tp)
    return found


# Shape names declared so far by the module being rendered.
_declared: set[str] = set()


def _render_class(model: type[Model], imports: set[str]) -> str:
    name = raw_name(model)
    fields = raw_fields(model)
    if not all(key.isidentifier() and not keyword.iskeyword(key) for key, _, _ in fields):
        return _render_functional(model, imports)
    total = all(required for _, _, required in fields) or not fields
    optional = not any(required for _, _, required in fields) and bool(fields)
    head = f"class {name}(TypedDict{', total=False' if optional else ''}):"
    lines = [head]
    for key, tp, required in fields:
        rendered = _render_type(tp, imports)
        if not total and not optional and not required:
            imports.add("from typing import NotRequired")
            rendered = f"NotRequired[{rendered}]"
        lines.append(f"    {key}: {rendered}")
    if len(lines) == 1:
        lines.append("    pass")
    return "\n".join(lines)


def _render_functional(model: type[Model], imports: set[str]) -> str:
    entries: list[str] = []
    for key, tp, required in raw_fields(model):
        rendered = _render_type(tp, imports)
        if not required:
            imports.add("from typing import NotRequired")
            rendered = f"NotRequired[{rendered}]"
        entries.append(f"    {_literal(key)}: {rendered},")
    name = raw_name(model)
    return (
        f"{name} = TypedDict(\n    {_literal(name)},\n    {{\n" + "\n".join(f"    {e}" for e in entries) + "\n    },\n)"
    )


_NAMES: dict[object, tuple[str, str | None]] = {
    int: ("int", None),
    str: ("str", None),
    float: ("float", None),
    bool: ("bool", None),
    bytes: ("bytes", None),
    type(None): ("None", None),
    None: ("None", None),
    datetime.datetime: ("datetime.datetime", "import datetime"),
    datetime.date: ("datetime.date", "import datetime"),
    ObjectId: ("ObjectId", "from bson import ObjectId"),
    Any: ("Any", "from typing import Any"),
    object: ("object", None),
}


def _render_type(tp: object, imports: set[str]) -> str:
    origin = get_origin(tp)
    args = get_args(tp)
    render: Callable[[object], str] = lambda inner: _render_type(inner, imports)  # noqa: E731
    if origin is typing.Annotated:
        return render(args[0])
    if tp in _NAMES:
        name, needed = _NAMES[tp]
        if needed:
            imports.add(needed)
        return name
    if isinstance(tp, type) and issubclass(tp, enum.Enum):
        imports.add("from typing import Literal")
        return f"Literal[{', '.join(_literal(member.value) for member in tp)}]"
    if isinstance(tp, type) and issubclass(tp, Model):
        # Quoted when it isn't declared yet: a model that contains itself.
        return raw_name(tp) if raw_name(tp) in _declared else _literal(raw_name(tp))
    if origin is Literal:
        imports.add("from typing import Literal")
        return f"Literal[{', '.join(_literal(arg) for arg in args)}]"
    if origin in (typing.Union, types.UnionType):
        return " | ".join(render(arg) for arg in args)
    if origin in (list, set, frozenset, tuple, dict):
        name = cast("type", origin).__name__
        if not args:
            return name
        inner = ", ".join("..." if arg is Ellipsis else render(arg) for arg in args)
        return f"{name}[{inner}]"
    if isinstance(tp, typing.TypeAliasType):
        # By name: aliases can be recursive (`JsonValue`).
        imports.add(f"from {tp.__module__} import {tp.__name__}")
        return tp.__name__
    raise TypeError(f"bsonix raw: can't write {tp!r} as source")
