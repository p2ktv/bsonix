from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast, final, overload

from .codec import encode
from .containers import PartialDict, PartialList
from .errors import MissingFieldError
from .expr import Expr

if TYPE_CHECKING:
    from .model import Model


@final
class _Missing:
    __slots__ = ()

    def __repr__(self) -> str:
        return "MISSING"


MISSING: Any = _Missing()


@dataclass(frozen=True, slots=True)
class FieldInfo:
    """What `field()` declares about a field."""

    default: object = MISSING
    default_factory: Callable[[], object] | None = None
    key: str | None = None
    index: bool = False
    unique: bool = False
    # None means "no key": assigning None removes it, and None is never stored.
    omit_none: bool = False
    # Whether the key is required in the stored shape (`bsonix raw`, JSON Schema); None decides by the default.
    required: bool | None = None

    @property
    def has_default(self) -> bool:
        return self.default is not MISSING or self.default_factory is not None

    def make_default(self) -> object:
        return self.default_factory() if self.default_factory is not None else self.default


def field(
    *,
    default: Any = MISSING,  # noqa: ANN401
    default_factory: Callable[[], Any] | None = None,
    key: str | None = None,
    index: bool = False,
    unique: bool = False,
    omit_none: bool = False,
    required: bool | None = None,
    init: bool = True,
) -> Any:  # noqa: ANN401
    """Declare a field's default, its key in MongoDB (`key`, e.g. `"_id"`) and a single-field index.

    `init` only exists for type checkers (`dataclass_transform`); every field is a constructor argument.
    """
    if default is not MISSING and default_factory is not None:
        raise TypeError("Pass default or default_factory, not both")
    if not init:
        raise TypeError("init=False is reserved for bsonix internals")
    if omit_none and (default is not None or default_factory is not None):
        raise TypeError("omit_none=True needs default=None: a missing key reads as None")
    if omit_none and required:
        raise TypeError("an omit_none field can't be required in the stored shape")
    return FieldInfo(default, default_factory, key, index, unique, omit_none, required)


class Field[T]:
    """A model field holding `T`. On the class it is an `Expr` for queries, on an instance the value itself.

    Instances keep the stored document as is; reads return its values without copying or validating.
    """

    __slots__ = ("info", "key", "name", "single", "wrap")

    def __init__(self, name: str, info: FieldInfo) -> None:
        self.name = name
        self.info = info
        self.key = info.key or name
        self.single = frozenset((self.key,))
        # Set when the model resolves its annotations: turns a stored dict back into an embedded model.
        self.wrap: Callable[[Any], Any] | _Missing | None = MISSING

    @overload
    def __get__[M: Model](self, obj: None, owner: type[M]) -> Expr[T, M]: ...
    @overload
    def __get__(self, obj: Model, owner: type[Model] | None = None) -> T: ...
    def __get__(self, obj: Model | None, owner: type[Model] | None = None) -> Any:
        if obj is None:
            return Expr[T, Any](self.key, (owner, self.name) if owner is not None else None)
        # The hot path of every read: kept to a dict lookup, a type check and a return.
        try:
            raw = obj._data[self.key]
        except KeyError:
            raw = self._default(obj)
        kind = raw.__class__
        if kind is list or kind is dict or kind is PartialDict or kind is PartialList:
            # Lists and embedded documents can change in place, unseen by `__set__`: `save()` checks and writes them.
            mark(obj, self.key, self.single)
        wrap = self.wrap
        if wrap is None or raw is None:
            return raw
        if isinstance(wrap, _Missing):
            type(obj).__bsonix_resolve__()
            wrap = self.wrap
            if wrap is None or isinstance(wrap, _Missing):
                return raw
        return wrap(raw)

    def _default(self, obj: Model) -> object:
        if obj._selected is not None and self.key not in obj._selected:
            raise MissingFieldError(f"{type(obj).__name__}.{self.name} wasn't loaded: add it to select()")
        if not self.info.has_default:
            raise MissingFieldError(f"{type(obj).__name__} has no value for {self.name!r}")
        if self.info.omit_none:
            return None
        raw = obj._data[self.key] = encode(self.info.make_default())
        mark(obj, self.key, self.single)
        return raw

    def __set__(self, obj: Model, value: T) -> None:
        encoded = encode(value)
        data = obj._data
        if encoded is None and self.info.omit_none:
            if self.key in data:
                del data[self.key]
                mark(obj, self.key, self.single)
            return
        # Assigning the stored value again (hooks that normalize, say) is no change for `save()`.
        if self.key in data and data[self.key] == encoded:
            return
        data[self.key] = encoded
        mark(obj, self.key, self.single)

    def __repr__(self) -> str:
        return f"Field({self.name!r}, key={self.key!r})"


def _set_changed_slowly(obj: Model, value: frozenset[str] | set[str]) -> None:
    object.__setattr__(obj, "_changed", value)


# Replaced by `model` once `Model` exists with the slot's own (faster) setter.
set_changed: Callable[[Model, frozenset[str] | set[str]], None] = _set_changed_slowly


def mark(obj: Model, key: str, single: frozenset[str]) -> None:
    """Note a changed key for `save()`. The first one stores the field's shared `{key}`, so a read that touches a
    single list or dict allocates nothing; a second key makes a set of its own."""
    changed = obj._changed
    if changed is None:
        set_changed(obj, single)
    elif changed.__class__ is frozenset:
        if key not in changed:
            set_changed(obj, {*changed, key})
    else:
        cast("set[str]", changed).add(key)
