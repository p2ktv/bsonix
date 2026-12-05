from __future__ import annotations

from collections.abc import Callable
from typing import Any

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


# Patched in after the class so type checkers keep `list`'s own signatures.
for _name in (
    "append", "extend", "insert", "remove", "pop", "clear", "sort", "reverse",
    "__setitem__", "__delitem__", "__iadd__", "__imul__",
):  # fmt: skip
    setattr(ModelList, _name, _syncing(_name))
