from __future__ import annotations

import inspect
import re
import sys
import typing
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, ClassVar, Self, cast, dataclass_transform, get_args, get_origin

from .codec import encode
from .containers import ModelList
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
                value = namespace.get(attr, MISSING)
                info = value if isinstance(value, FieldInfo) else FieldInfo(default=value)
                fields[attr] = namespace[attr] = Field(attr, info)
        # No `__dict__` on models: assigning a name that isn't a field (a typo) raises instead of passing silently.
        namespace.setdefault("__slots__", ())
        namespace["__bsonix_fields__"] = fields
        meta_version = getattr(namespace.get("Meta"), "version", None)
        inherited = max((getattr(base, "__bsonix_version__", 0) for base in bases), default=0)
        namespace["__bsonix_version__"] = meta_version if isinstance(meta_version, int) else inherited
        namespace["__bsonix_resolved__"] = False
        return super().__new__(mcs, name, bases, namespace, **kwargs)


class Model(metaclass=ModelMeta):
    """Base of documents and embedded documents: a typed view over the stored dict."""

    __slots__ = ("_changed", "_data", "_selected")
    __bsonix_fields__: ClassVar[dict[str, Field[Any]]]
    __bsonix_resolved__: ClassVar[bool]
    __bsonix_checkers__: ClassVar[dict[str, Checker]]
    __bsonix_validators__: ClassVar[dict[str, list[Callable[[Any], Any]]]]
    __bsonix_hooks__: ClassVar[dict[str, list[Callable[..., Any]]]]
    # `Meta.version`: 0 for unversioned models, which store no version at all.
    __bsonix_version__: ClassVar[int]
    __bsonix_steps__: ClassVar[dict[int, Step]]

    if TYPE_CHECKING:
        # The stored document. Declared with `init=False` so `dataclass_transform` keeps it out of `__init__`.
        _data: dict[str, Any] = field(init=False)
        # Keys `save()` writes: None writes the whole document (it was never stored), otherwise these with `$set`.
        _changed: set[str] | None = field(init=False)
        # The keys a `select()` loaded; None for a whole document. Other fields raise instead of showing defaults.
        _selected: frozenset[str] | None = field(init=False)

    def __init__(self, **values: Any) -> None:  # noqa: ANN401
        cls = type(self)
        cls.__bsonix_resolve__()
        data: dict[str, Any] = {}
        for attr, f in cls.__bsonix_fields__.items():
            if attr in values:
                data[f.key] = encode(values.pop(attr))
            elif f.info.has_default:
                data[f.key] = encode(f.info.make_default())
            else:
                raise TypeError(f"{cls.__name__}() missing field {attr!r}")
        if values:
            raise TypeError(f"{cls.__name__}() got unknown fields {sorted(values)}")
        if cls.__bsonix_version__:
            data[VERSION_KEY] = cls.__bsonix_version__
        object.__setattr__(self, "_data", data)
        object.__setattr__(self, "_changed", None)
        object.__setattr__(self, "_selected", None)
        self.validate()

    @classmethod
    def from_raw(cls, raw: dict[str, Any], *, selected: frozenset[str] | None = None) -> Self:
        """Wrap a stored document without copying or validating it; this is how reads build models.

        `selected` marks a partial document (from `select()`): only those keys may be read, saved or validated.
        """
        obj = object.__new__(cls)
        changed: set[str] | None = set()
        # An upgraded document is written whole by the next `save()`; a partial one is upgraded only in memory.
        if cls.__bsonix_version__ and upgrade(cls, raw) and selected is None:
            changed = None
        object.__setattr__(obj, "_data", raw)
        object.__setattr__(obj, "_changed", changed)
        object.__setattr__(obj, "_selected", selected)
        return obj

    def to_raw(self) -> dict[str, Any]:
        """Return the document as it is stored (the same dict, not a copy)."""
        return self._data

    def validate(self) -> Self:
        """Check every field against its type, constraints and validators; raise `ValidationError` with all problems."""
        errors: list[tuple[str, str]] = []
        checked = type(self).__bsonix_check__(self._data, "", errors, only=self._selected)
        if errors:
            raise ValidationError(type(self).__name__, errors)
        self._data.update(checked)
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
        cls.__bsonix_resolve__()
        out: dict[str, Any] = {}
        for attr, f in cls.__bsonix_fields__.items():
            if only is not None and f.key not in only:
                continue
            path = f"{prefix}{attr}"
            if f.key not in data:
                if not f.info.has_default:
                    errors.append((path, "field required"))
                continue
            out[f.key] = cls.__bsonix_check_field__(attr, data[f.key], path, errors)
        return {**data, **out}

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
        for attr, f in cls.__bsonix_fields__.items():
            value_type = _field_value_type(hints[attr])
            checkers[attr] = compile_checker(value_type)
            f.wrap = _wrapper(value_type)
        cls.__bsonix_checkers__ = checkers
        cls.__bsonix_validators__ = _collect(cls, _VALIDATOR_ATTR)
        cls.__bsonix_hooks__ = _collect(cls, _HOOK_ATTR)
        cls.__bsonix_steps__ = collect_steps(cls, cls.__bsonix_version__)
        cls.__bsonix_resolved__ = True


class EmbeddedDocument(Model):
    """A model stored inside another document."""

    __slots__ = ()


def _field_value_type(hint: object) -> object:
    args = get_args(hint)
    return args[0] if get_origin(hint) is Field and args else Any


def _wrapper(value_type: object) -> Callable[[Any], Any] | None:
    # Embedded models (alone, optional or in a list) come back as models; everything else is returned as stored.
    origin = get_origin(value_type)
    args = get_args(value_type)
    if origin is typing.Annotated:
        return _wrapper(args[0])
    if isinstance(value_type, type) and issubclass(value_type, Model):
        return value_type.from_raw
    if origin in (typing.Union, __import__("types").UnionType):
        models = [arg for arg in args if isinstance(arg, type) and issubclass(arg, Model)]
        if len(models) == 1:
            return models[0].from_raw
    if origin is list and args and isinstance(args[0], type) and issubclass(args[0], Model):
        item = args[0].from_raw
        return lambda raw: ModelList(raw, item)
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
    # `@validator` sits on top of `@classmethod`; the marker lives on the function inside.
    if isinstance(value, classmethod | staticmethod):
        return cast("object", value.__func__)
    return value


def is_coroutine_function(func: Callable[..., Any]) -> bool:
    return inspect.iscoroutinefunction(func)
