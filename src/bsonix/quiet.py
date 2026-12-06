from __future__ import annotations

import functools
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextvars import ContextVar, Token
from typing import TYPE_CHECKING, Any, Literal, Protocol, Self, cast

from pymongo.errors import DuplicateKeyError as PyMongoDuplicateKeyError
from pymongo.errors import PyMongoError

from .session import current_session

if TYPE_CHECKING:
    from types import TracebackType

    from .document import Document

log = logging.getLogger("bsonix")

type ErrorMode = Literal["raise", "quiet"]
type ErrorListener = Callable[[type["Document"], str, PyMongoError], None]

_raising: ContextVar[bool] = ContextVar("bsonix_raising", default=False)
_listeners: list[ErrorListener] = []


class raising:
    """`with raising():` lets database errors through inside the block, also for models declared with
    `errors="quiet"`."""

    __slots__ = ("_token",)

    def __enter__(self) -> Self:
        self._token: Token[bool] = _raising.set(True)
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        _raising.reset(self._token)


def on_error(listener: ErrorListener) -> ErrorListener:
    """Call `listener(model, operation, error)` for every error a quiet model swallows; usable as a decorator."""
    _listeners.append(listener)
    return listener


def swallows(model: type[Document], error: PyMongoError) -> bool:
    """Whether a quiet call of `model` hides `error`. Never a duplicate key (code branches on it) nor inside a
    transaction (the code after it would run on an aborted transaction)."""
    return (
        model.__bsonix_errors__ == "quiet"
        and not _raising.get()
        and current_session() is None
        and not isinstance(error, PyMongoDuplicateKeyError)
    )


def report(model: type[Document], operation: str, error: PyMongoError) -> None:
    log.error("%s.%s failed, returning the empty result", model.__name__, operation, exc_info=error)
    for listener in _listeners:
        try:
            listener(model, operation, error)
        except Exception:
            log.exception("bsonix error listener failed")


def _model_of(owner: object) -> type[Document]:
    # Classmethods get the model, instances are one; queries, bulks and aggregations hold theirs.
    if isinstance(owner, type):
        return cast("type[Document]", owner)
    for attribute in ("_model", "_source"):
        model: object = getattr(owner, attribute, None)
        if isinstance(model, type):
            return cast("type[Document]", model)
    return cast("type[Document]", type(owner))


class _Guard(Protocol):
    def __call__[**P, R](self, func: Callable[P, Awaitable[R]], /) -> Callable[P, Awaitable[R]]: ...


def guarded(empty: Callable[[Any], object]) -> _Guard:
    """Return `empty(owner)` instead of raising a database error when the model is quiet (see `swallows`)."""

    def decorate[**P, R](func: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
        @functools.wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            try:
                return await func(*args, **kwargs)
            except PyMongoError as error:
                model = _model_of(args[0])
                if not swallows(model, error):
                    raise
                report(model, func.__name__, error)
                return cast("R", empty(args[0]))

        return wrapper

    return decorate


async def guarded_iter[T](owner: object, operation: str, items: AsyncIterator[T]) -> AsyncIterator[T]:
    """`items`, ending early instead of raising a database error when the model is quiet."""
    try:
        async for item in items:
            yield item
    except PyMongoError as error:
        model = _model_of(owner)
        if not swallows(model, error):
            raise
        report(model, operation, error)


def nothing(_: object) -> None:
    return None


def no_items(_: object) -> list[Any]:
    return []


def zero(_: object) -> int:
    return 0


def false(_: object) -> bool:
    return False


def itself[T](owner: T) -> T:
    return owner
