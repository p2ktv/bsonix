from __future__ import annotations

import inspect
import re
import sys
import typing
from collections.abc import Callable, Iterable
from functools import partial
from typing import TYPE_CHECKING, Any, ClassVar, Self, cast, dataclass_transform, get_args, get_origin

from . import fields as fields_module
from .codec import encode
from .compiled import CheckFn, InitFn, compile_check, compile_init
from .containers import PARTIAL, ModelDict, ModelList, PartialDict, as_partial
from .descriptors import Guarded, PlainField, guard, is_plain
from .errors import ValidationError
from .fields import MISSING, Field, FieldInfo, field
from .validation import Checker, compile_checker
from .versioning import VERSION_KEY, Step, collect_steps, upgrade

_FIELD_ANNOTATION = re.compile(r"^(?:[\w.]+\.)?Field\[")
_VALIDATOR_ATTR = "__bsonix_validator__"
_HOOK_ATTR = "__bsonix_hook__"


def validator(*names: str) -> Callable[[Callable[..., Any]], Any]:
    """Run a classmethod after the type check of the named fields; it returns the value to store or raises
    `ValueError`. Stack it on `@classmethod`."""

    def mark(func: Callable[..., Any]) -> Any:  # noqa: ANN401
        setattr(_unwrap(func), _VALIDATOR_ATTR, names)
        return func

    return mark


def before_save[F: Callable[..., Any]](func: F) -> F:
    """Run a method (sync or async) right before `insert()` and `save()` validate and write the document."""
    setattr(func, _HOOK_ATTR, "before_save")
    return func


def _own_annotations(namespace: dict[str, Any]) -> dict[str, Any]:
    annotations = namespace.get("__annotations__")
    if isinstance(annotations, dict):
        return cast("dict[str, Any]", annotations)
    if sys.version_info >= (3, 14):
        # Python 3.14 evaluates annotations lazily; FORWARDREF keeps names defined later as references.
        import annotationlib

        annotate = annotationlib.get_annotate_from_class_namespace(namespace)
        if annotate is not None:
            return annotationlib.call_annotate_function(annotate, annotationlib.Format.FORWARDREF)
    return {}


def _is_field_annotation(annotation: object) -> bool:
    if isinstance(annotation, str):
        return bool(_FIELD_ANNOTATION.match(annotation))
    return annotation is Field or get_origin(annotation) is Field


@dataclass_transform(kw_only_default=True, field_specifiers=(field, FieldInfo))
class ModelMeta(type):
    """Turn `Field[...]` annotations into descriptors; types resolve lazily, so models may reference later ones."""

    def __new__(
        mcs,
        name: str,
        bases: tuple[type, ...],
        namespace: dict[str, Any],
        **kwargs: Any,  # noqa: ANN401
    ) -> ModelMeta:
        fields: dict[str, Field[Any]] = {}
        for base in reversed(bases):
            fields.update(getattr(base, "__bsonix_fields__", {}))
        for attr, annotation in _own_annotations(namespace).items():
            if _is_field_annotation(annotation):
                taken = next(
                    (base for base in bases for k in base.__mro__ if attr in vars(k) and attr not in fields), None
                )
                if taken is not None or attr.startswith("_"):
                    # A field would hide the method (`Model.count()` stopping to work) or bsonix's own state.
                    raise TypeError(f"{name}.{attr}: the name is taken by {taken.__name__ if taken else 'bsonix'}")
                value = namespace.get(attr, MISSING)
                info = value if isinstance(value, FieldInfo) else FieldInfo(default=value)
                fields[attr] = namespace[attr] = Field(attr, info)
        # Models get their `__dict__` from `Model` (the stored document); `__setattr__` rejects names that aren't
        # fields, so a typo raises instead of passing silently.
        namespace.setdefault("__slots__", ())
        guard(namespace)
        namespace["__bsonix_fields__"] = fields
        meta_version = getattr(namespace.get("Meta"), "version", None)
        inherited = max((getattr(base, "__bsonix_version__", 0) for base in bases), default=0)
        namespace["__bsonix_version__"] = meta_version if isinstance(meta_version, int) else inherited
        namespace["__bsonix_resolved__"] = False
        return super().__new__(mcs, name, bases, namespace, **kwargs)


class Model(metaclass=ModelMeta):
    """Base of documents and embedded documents: a typed view over the stored dict."""

    __slots__ = ("__dict__", "_changed", "_data", "_selected", "_whole")
    __bsonix_fields__: ClassVar[dict[str, Field[Any]]]
    __bsonix_resolved__: ClassVar[bool]
    __bsonix_checkers__: ClassVar[dict[str, Checker]]
    # Per field, resolved once: attribute, stored key, has a default, checker, validators.
    __bsonix_plan__: ClassVar[tuple[tuple[str, str, bool, Checker, tuple[Callable[[Any], Any], ...]], ...]]
    # Generated per model (see `compiled`): the constructor's field handling and the full check.
    __bsonix_init__: ClassVar[InitFn]
    __bsonix_fastcheck__: ClassVar[CheckFn]
    __bsonix_validators__: ClassVar[dict[str, list[Callable[[Any], Any]]]]
    __bsonix_hooks__: ClassVar[dict[str, list[Callable[..., Any]]]]
    # `Meta.version`: 0 for unversioned models, which store no version at all.
    __bsonix_version__: ClassVar[int]
    __bsonix_steps__: ClassVar[dict[int, Step]]
    # Polymorphic documents (see `Document`): the stored key naming the variant, and this class's own value.
    __bsonix_tag_field__: ClassVar[str | None] = None
    __bsonix_tag__: ClassVar[str | None] = None

    if TYPE_CHECKING:
        # The stored document. Declared with `init=False` so `dataclass_transform` keeps it out of `__init__`.
        _data: dict[str, Any] = field(init=False)
        # Keys assigned (or read as lists and dicts, which change in place) since the last check or write:
        # `save()` validates these and sends them with `$set`.
        # None until the first change: reads build many models, and an empty set each costs allocations and GC work.
        _changed: set[str] | frozenset[str] | None = field(init=False)
        # `save()` writes the whole document: it was never stored, or a read upgraded it to a new version.
        _whole: bool = field(init=False)
        # The keys a `select()` loaded; None for a whole document. Other fields raise instead of showing defaults.
        _selected: frozenset[str] | None = field(init=False)

    def __init__(self, **values: Any) -> None:  # noqa: ANN401
        cls = type(self)
        if not cls.__dict__.get("__bsonix_resolved__", False):
            cls.__bsonix_resolve__()
        tag = cls.__bsonix_tag__
        if tag is not None:
            values = _with_tag(cls, values, tag)
        data = cls.__bsonix_init__(values)
        if cls.__bsonix_version__:
            data[VERSION_KEY] = cls.__bsonix_version__
        if tag is not None:
            data[cast("str", cls.__bsonix_tag_field__)] = tag
        _set_data(self, data)
        _set_dict(self, data)
        _set_changed(self, None)
        _set_selected(self, None)
        _set_whole(self, True)
        self.validate()

    @classmethod
    def from_raw(cls, raw: dict[str, Any], *, selected: frozenset[str] | None = None) -> Self:
        """Wrap a stored document without copying or validating it; this is how reads build models.

        `selected` marks a partial document (from `select()`): only those keys may be read, saved or validated.
        """
        obj = _new(cls)
        _set_data(obj, raw)
        _set_dict(obj, raw)
        _set_changed(obj, None)
        # `_selected` and `_whole` stay unset on the common path: `__getattr__` supplies their defaults.
        if selected is not None:
            _set_selected(obj, selected)
            for key in selected:
                if key[:1] == PARTIAL and (value := raw.get(key[1:])) is not None:
                    raw[key[1:]] = as_partial(value)
        elif raw.__class__ is PartialDict:
            # Built from a subdocument loaded in part: only what it holds was loaded.
            _set_selected(obj, frozenset(raw))
        # An upgraded document is checked and written whole by the next `save()`; a partial one is upgraded only in
        # memory.
        elif cls.__bsonix_version__ and upgrade(cls, raw):
            _set_changed(obj, {f.key for f in cls.__bsonix_fields__.values()})
            _set_whole(obj, True)
        return obj

    @classmethod
    def __bsonix_builder__(cls, selected: frozenset[str] | None = None) -> Callable[[dict[str, Any]], Self]:
        """`from_raw` for many documents of one query, without its per-call checks where they don't apply."""
        if selected is not None or cls.__bsonix_version__:
            return lambda raw: cls.from_raw(raw, selected=selected)
        return partial(_build, cls)

    if not TYPE_CHECKING:
        # Hidden from type checkers, which would otherwise accept any attribute name on models.
        def __setattr__(self, name: str, value: object) -> None:
            field = type(self).__bsonix_fields__.get(name)
            if field is None:
                raise AttributeError(f"{type(self).__name__!r} object has no field {name!r}")
            field.__set__(self, value)

        def __getattr__(self, name: str) -> object:
            if name == "_selected":
                return None
            if name == "_whole":
                return False
            fields = type(self).__bsonix_fields__
            if name in fields:
                # A field raised `MissingFieldError` (an `AttributeError`); raise it again instead of hiding it.
                return fields[name].__get__(self, type(self))
            raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")

    def _load(self, raw: dict[str, Any]) -> None:
        """Replace the document with a freshly read one."""
        _set_data(self, raw)
        _set_dict(self, raw)
        _set_selected(self, None)
        self._mark_stored()

    def _mark_stored(self) -> None:
        """The document now matches the stored one: nothing to check or write."""
        _set_changed(self, None)
        _set_whole(self, False)

    def to_raw(self) -> dict[str, Any]:
        """Return the document as it is stored (the same dict, not a copy)."""
        return self._data

    def validate(self, *, only: Iterable[str] | None = None) -> Self:
        """Check every field (or the stored keys in `only`) against its type, constraints and validators; raise
        `ValidationError` with all problems. Values are normalized in place (enums to values, ints to floats)."""
        keys = self._selected
        if only is not None:
            keys = frozenset(only) if keys is None else keys & frozenset(only)
        errors: list[tuple[str, str]] = []
        type(self).__bsonix_check__(self._data, "", errors, only=keys)
        if errors:
            raise ValidationError(type(self).__name__, errors)
        return self

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Model) and type(other) is type(self) and other._data == self._data

    __hash__ = None  # type: ignore[assignment]  # pyright: ignore[reportAssignmentType]

    def __repr__(self) -> str:
        values = ", ".join(f"{attr}={self._data.get(f.key, MISSING)!r}" for attr, f in self.__bsonix_fields__.items())
        return f"{type(self).__name__}({values})"

    @classmethod
    def __bsonix_check__(
        cls, data: dict[str, Any], prefix: str, errors: list[tuple[str, str]], *, only: frozenset[str] | None = None
    ) -> dict[str, Any]:
        """Check `data` in place (normalizing values) and return it."""
        if not cls.__dict__.get("__bsonix_resolved__", False):
            cls.__bsonix_resolve__()
        if only is None:
            cls.__bsonix_fastcheck__(data, prefix, errors)
            return data
        for attr, key, has_default, checker, validators in cls.__bsonix_plan__:
            if key not in only:
                continue
            path = f"{prefix}{attr}" if prefix else attr
            if key not in data:
                if not has_default:
                    errors.append((path, "field required"))
                continue
            value = data[key]
            before = len(errors)
            checked = checker(value, path, errors)
            if validators and len(errors) == before:
                for check in validators:
                    try:
                        checked = encode(check(checked))
                    except ValueError as exc:
                        errors.append((path, str(exc)))
            if checked is not value:
                data[key] = checked
        return data

    @classmethod
    def __bsonix_check_field__(cls, attr: str, value: object, path: str, errors: list[tuple[str, str]]) -> object:
        """Check one field value (type, constraints, then validators) and return it as it is stored."""
        cls.__bsonix_resolve__()
        before = len(errors)
        value = cls.__bsonix_checkers__[attr](value, path, errors)
        if len(errors) == before:
            for check in cls.__bsonix_validators__.get(attr, []):
                try:
                    value = encode(check(value))
                except ValueError as exc:
                    errors.append((path, str(exc)))
        return value

    @classmethod
    def __bsonix_resolve__(cls) -> None:
        """Resolve the field types once, on first use."""
        if cls.__dict__.get("__bsonix_resolved__", False):
            return
        hints = typing.get_type_hints(cls, include_extras=True)
        checkers: dict[str, Checker] = {}
        value_types: dict[str, object] = {}
        for attr, f in cls.__bsonix_fields__.items():
            value_type = value_types[attr] = _field_value_type(hints[attr])
            checkers[attr] = compile_checker(value_type)
            f.wrap = _wrapper(value_type)
            # Read straight from the instance dict from now on (see `descriptors`); the stored key must match the
            # attribute name for that.
            if f.wrap is None and f.key == attr and is_plain(value_type):
                type.__setattr__(cls, attr, PlainField(f))
        cls.__bsonix_checkers__ = checkers
        cls.__bsonix_validators__ = _collect(cls, _VALIDATOR_ATTR)
        cls.__bsonix_plan__ = tuple(
            (attr, f.key, f.info.has_default, checkers[attr], tuple(cls.__bsonix_validators__.get(attr, ())))
            for attr, f in cls.__bsonix_fields__.items()
        )
        cls.__bsonix_init__ = compile_init(cls, value_types)
        cls.__bsonix_fastcheck__ = compile_check(cls, value_types)
        cls.__bsonix_hooks__ = _collect(cls, _HOOK_ATTR)
        cls.__bsonix_steps__ = collect_steps(cls, cls.__bsonix_version__)
        cls.__bsonix_resolved__ = True


# Slot setters and `object.__new__`, bound once: reads build every model through these.
_new = object.__new__
_set_data = cast("Any", Model)._data.__set__
_set_changed = cast("Any", Model)._changed.__set__
fields_module.set_changed = _set_changed
_set_selected = cast("Any", Model)._selected.__set__
_set_whole = cast("Any", Model)._whole.__set__
_set_dict = Model.__dict__["__dict__"].__set__


def _with_tag(cls: type[Model], values: dict[str, Any], tag: str) -> dict[str, Any]:
    # A declared tag field is filled in; another value would store the document as a different variant.
    key = cls.__bsonix_tag_field__
    attr = next((name for name, f in cls.__bsonix_fields__.items() if f.key == key), None)
    if attr is None:
        return values
    given = values.get(attr, tag)
    if given != tag:
        raise ValueError(f"{cls.__name__}.{attr} is always {tag!r}, not {given!r}")
    return {**values, attr: tag}


def _build[M: Model](cls: type[M], raw: dict[str, Any]) -> M:
    obj = _new(cls)
    _set_data(obj, raw)
    _set_dict(obj, raw)
    _set_changed(obj, None)
    return obj


class EmbeddedDocument(Model):
    """A model stored inside another document."""

    __slots__ = ()


def _field_value_type(hint: object) -> object:
    args = get_args(hint)
    return args[0] if get_origin(hint) is Field and args else Any


def _wrapper(value_type: object) -> Callable[[Any], Any] | None:
    # Embedded models (alone, optional, in a list or as dict values) come back as models; everything else is
    # returned as stored.
    origin = get_origin(value_type)
    args = get_args(value_type)
    if origin is typing.Annotated:
        return _wrapper(args[0])
    if isinstance(value_type, type) and issubclass(value_type, Model):
        return value_type.from_raw
    if origin in (typing.Union, __import__("types").UnionType):
        present = [arg for arg in args if arg is not type(None)]
        # `X | None` reads like `X`: a stored None never reaches the wrapper.
        if len(present) == 1:
            return _wrapper(present[0])
        models = [arg for arg in args if isinstance(arg, type) and issubclass(arg, Model)]
        if len(models) == 1:
            return models[0].from_raw
    if origin is list and args and isinstance(args[0], type) and issubclass(args[0], Model):
        item = args[0].from_raw
        return lambda raw: ModelList(raw, item)
    if origin is dict and len(args) == 2 and isinstance(args[1], type) and issubclass(args[1], Model):
        value = args[1].from_raw
        return lambda raw: ModelDict[str, Model](raw, value)
    return None


def _collect(cls: type, marker: str) -> dict[str, list[Callable[..., Any]]]:
    found: dict[str, list[Callable[..., Any]]] = {}
    for klass in reversed(cls.__mro__):
        for attr, value in vars(klass).items():
            tag: object = getattr(_unwrap(value), marker, None)
            if tag is None:
                continue
            bound = getattr(cls, attr)
            keys = cast("tuple[str, ...]", tag) if isinstance(tag, tuple) else (cast("str", tag),)
            for key in keys:
                found.setdefault(key, []).append(bound)
    return found


def _unwrap(value: object) -> object:
    # Methods are `Guarded` (see `descriptors`), and `@validator` sits on top of `@classmethod`: the marker lives on
    # the function inside both.
    if isinstance(value, Guarded):
        value = cast("object", value.inner)
    if isinstance(value, classmethod | staticmethod):
        return cast("object", value.__func__)
    return value


def is_coroutine_function(func: Callable[..., Any]) -> bool:
    return inspect.iscoroutinefunction(func)
