from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast

from .codec import encode


class ModelList[T](list[T]):
    """What a `list[EmbeddedDocument]` field returns: changes in place reach the stored document.

    The items share their dicts with the stored list, so editing an item needs no syncing; adding, removing or
    reordering items rewrites the stored list.
    """

    __slots__ = ("_raw",)

    def __init__(self, raw: list[Any], wrap: Callable[[Any], T]) -> None:
        super().__init__(wrap(entry) for entry in raw)
        self._raw = raw

    def _sync(self) -> None:
        self._raw[:] = [encode(item) for item in self]


def _syncing(name: str) -> Callable[..., Any]:
    method: Callable[..., Any] = getattr(list, name)

    def call(self: ModelList[Any], *args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
        result = method(self, *args, **kwargs)
        self._sync()
        return result

    call.__name__ = name
    return call


class ModelDict[K, V](dict[K, V]):
    """What a `dict[str, EmbeddedDocument]` field returns: changes in place reach the stored document, as with
    `ModelList`."""

    __slots__ = ("_raw",)

    def __init__(self, raw: dict[Any, Any], wrap: Callable[[Any], V]) -> None:
        super().__init__((key, wrap(entry)) for key, entry in raw.items())
        self._raw = raw

    def _sync(self) -> None:
        self._raw.clear()
        self._raw.update((key, encode(item)) for key, item in self.items())


def _syncing_dict(name: str) -> Callable[..., Any]:
    method: Callable[..., Any] = getattr(dict, name)

    def call(self: ModelDict[Any, Any], *args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
        result = method(self, *args, **kwargs)
        self._sync()
        return result

    call.__name__ = name
    return call


# Patched in after the classes so type checkers keep `list`'s and `dict`'s own signatures.
for _name in (
    "append", "extend", "insert", "remove", "pop", "clear", "sort", "reverse",
    "__setitem__", "__delitem__", "__iadd__", "__imul__",
):  # fmt: skip
    setattr(ModelList, _name, _syncing(_name))

for _name in ("__setitem__", "__delitem__", "__ior__", "pop", "popitem", "clear", "update", "setdefault"):
    setattr(ModelDict, _name, _syncing_dict(_name))


# In a partial document's `_selected`, marks a top-level key loaded in part; no stored key starts with it.
PARTIAL = "~"


class PartialDict(dict[str, Any]):
    """A stored subdocument loaded in part (`FindQuery.select`): an embedded model built from it knows its keys are
    all that was loaded, so reading another field raises instead of returning a default."""

    __slots__ = ()


class PartialList(list[Any]):
    """A stored list loaded in part, holding `PartialDict` items."""

    __slots__ = ()


def as_partial(value: object) -> object:
    """Mark a loaded-in-part value, and every subdocument inside it."""
    if isinstance(value, dict):
        return PartialDict({key: as_partial(item) for key, item in cast("dict[str, object]", value).items()})
    if isinstance(value, list):
        return PartialList(as_partial(item) for item in cast("list[object]", value))
    return value
