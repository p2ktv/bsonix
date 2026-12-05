from __future__ import annotations

from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Any

from pymongo import AsyncMongoClient
from pymongo.asynchronous.client_session import AsyncClientSession

from .errors import NotConnectedError

# The session of the transaction the running task is in; every bsonix operation passes it to the driver.
_current: ContextVar[AsyncClientSession | None] = ContextVar("bsonix_session", default=None)
_client: list[AsyncMongoClient[dict[str, Any]]] = []


def current_session() -> AsyncClientSession | None:
    """The session of the surrounding `transaction()`, or None outside one."""
    return _current.get()


def set_default_client(client: AsyncMongoClient[dict[str, Any]] | None) -> None:
    _client[:] = [client] if client is not None else []


def _resolve(client: AsyncMongoClient[dict[str, Any]] | None) -> AsyncMongoClient[dict[str, Any]]:
    if client is not None:
        return client
    if not _client:
        raise NotConnectedError("transactions need connect() first, or pass client=")
    return _client[0]


@asynccontextmanager
async def transaction(client: AsyncMongoClient[dict[str, Any]] | None = None) -> AsyncGenerator[AsyncClientSession]:
    """Run the block in one transaction: committed when it ends, aborted when it raises.

    Every bsonix call inside joins it, including calls in functions it awaits. A nested `transaction()` joins the
    outer one. Needs a replica set or sharded cluster. Retries nothing: for that, use `run_in_transaction`.
    """
    if (session := _current.get()) is not None:
        yield session
        return
    async with _resolve(client).start_session() as session, await session.start_transaction():
        token = _current.set(session)
        try:
            yield session
        finally:
            _current.reset(token)


async def run_in_transaction[T](
    callback: Callable[[], Awaitable[T]], client: AsyncMongoClient[dict[str, Any]] | None = None
) -> T:
    """Run `callback` in a transaction and retry it on transient errors (write conflicts, elections).

    `callback` may run more than once, so it should only touch the database.
    """
    if _current.get() is not None:
        return await callback()

    async with _resolve(client).start_session() as session:

        async def attempt(active: AsyncClientSession) -> T:
            token = _current.set(active)
            try:
                return await callback()
            finally:
                _current.reset(token)

        return await session.with_transaction(attempt)
