from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, final, overload

from .codec import encode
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
    init: bool = True,
) -> Any:  # noqa: ANN401
    """Declare a field's default, its key in MongoDB (`key`, e.g. `"_id"`) and a single-field index.

    `init` only exists for type checkers (`dataclass_transform`); every field is a constructor argument.
    """
    if default is not MISSING and default_factory is not None:
        raise TypeError("Pass default or default_factory, not both")
    if not init:
        raise TypeError("init=False is reserved for bsonix internals")
    return FieldInfo(default, default_factory, key, index, unique)


class Field[T]:
    """A model field holding `T`. On the class it is an `Expr` for queries, on an instance the value itself.

    Instances keep the stored document as is; reads return its values without copying or validating.
    """

    __slots__ = ("info", "key", "name", "wrap")

    def __init__(self, name: str, info: FieldInfo) -> None:
        self.name = name
        self.info = info
        self.key = info.key or name
        # Set when the model resolves its annotations: turns a stored dict back into an embedded model.
        self.wrap: Callable[[Any], Any] | _Missing | None = MISSING

    @overload
    def __get__[M: Model](self, obj: None, owner: type[M]) -> Expr[T, M]: ...
    @overload
    def __get__(self, obj: Model, owner: type[Model] | None = None) -> T: ...
    def __get__(self, obj: Model | None, owner: type[Model] | None = None) -> Any:
        if obj is None:
            return Expr[T, Any](self.key, (owner, self.name) if owner is not None else None)
        data = obj._data
        try:
            raw = data[self.key]
        except KeyError:
            if obj._selected is not None and self.key not in obj._selected:
                raise MissingFieldError(f"{type(obj).__name__}.{self.name} wasn't loaded: add it to select()") from None
            if not self.info.has_default:
                raise MissingFieldError(f"{type(obj).__name__} has no value for {self.name!r}") from None
            raw = data[self.key] = encode(self.info.make_default())
            _mark(obj, self.key)
        if _mutable(raw):
            # Lists and embedded documents can change in place, unseen by `__set__`: `save()` writes them too.
            _mark(obj, self.key)
        wrap = self.wrap
        if isinstance(wrap, _Missing):
            type(obj).__bsonix_resolve__()
            wrap = self.wrap
        return raw if wrap is None or raw is None or isinstance(wrap, _Missing) else wrap(raw)

    def __set__(self, obj: Model, value: T) -> None:
        encoded = encode(value)
        data = obj._data
        # Assigning the stored value again (hooks that normalize, say) is no change for `save()`.
        if self.key in data and data[self.key] == encoded:
            return
        data[self.key] = encoded
        _mark(obj, self.key)

    def __repr__(self) -> str:
        return f"Field({self.name!r}, key={self.key!r})"


def _mark(obj: Model, key: str) -> None:
    changed = obj._changed
    if changed is not None:
        changed.add(key)


def _mutable(raw: object) -> bool:
    return isinstance(raw, list | dict)
