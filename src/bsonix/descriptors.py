from __future__ import annotations

import datetime
import enum
import types
import typing
from typing import TYPE_CHECKING, Any, Literal, get_args, get_origin

from bson import ObjectId

if TYPE_CHECKING:
    from .fields import Field
    from .model import Model

# Models share their stored dict as the instance `__dict__`, so a plain field reads at C speed: Python finds the
# value in the instance dict before it looks at the class. That only works for non-data descriptors, and it means a
# stored key could shadow anything else that isn't a data descriptor. Both kinds below take care of that.


class PlainField:
    """What a field whose value is returned as stored becomes once its model resolves: only consulted when the
    stored document lacks the key (a default, or a field `select()` didn't load)."""

    __slots__ = ("field",)

    def __init__(self, field: Field[Any]) -> None:
        self.field = field

    def __get__(self, obj: Model | None, owner: type[Model] | None = None) -> Any:  # noqa: ANN401
        field: Any = self.field
        return field.__get__(obj, owner)


class Guarded:
    """A method (plain, class or static) wrapped as a data descriptor, so a stored key of the same name can't
    shadow it."""

    __slots__ = ("inner",)

    def __init__(self, inner: Any) -> None:  # noqa: ANN401
        self.inner = inner

    def __get__(self, obj: object, owner: type | None = None) -> Any:  # noqa: ANN401
        return self.inner.__get__(obj, owner)

    def __set__(self, obj: object, value: object) -> None:
        raise AttributeError(f"{type(obj).__name__}.{getattr(self.inner, '__name__', '?')} is a method, not a field")


def guard(namespace: dict[str, Any]) -> None:
    for name, value in list(namespace.items()):
        if name.startswith("__"):
            continue
        if isinstance(value, types.FunctionType | classmethod | staticmethod):
            namespace[name] = Guarded(value)


_PLAIN_TYPES: tuple[type, ...] = (str, int, float, bool, datetime.datetime, ObjectId, bytes, types.NoneType)


def is_plain(tp: object) -> bool:
    """Whether values of `tp` are returned exactly as stored and can't change in place."""
    origin = get_origin(tp)
    if origin is typing.Annotated:
        return is_plain(get_args(tp)[0])
    if origin is Literal:
        return True
    if origin in (typing.Union, types.UnionType):
        return all(is_plain(arg) for arg in get_args(tp))
    if tp is None:
        return True
    return isinstance(tp, type) and (tp in _PLAIN_TYPES or issubclass(tp, enum.Enum))
