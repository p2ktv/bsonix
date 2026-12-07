from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from pymongo import AsyncMongoClient
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.asynchronous.database import AsyncDatabase

from .errors import NotConnectedError
from .session import set_default_client

if TYPE_CHECKING:
    from .document import Document

_collections: dict[type[Document], AsyncCollection[dict[str, Any]]] = {}
_clients: list[AsyncMongoClient[dict[str, Any]]] = []


async def connect(
    target: str | AsyncMongoClient[dict[str, Any]],
    *,
    database: str,
    models: Iterable[type[Document]],
    create_indexes: bool = False,
) -> AsyncDatabase[dict[str, Any]]:
    """Connect (or reuse a client) and register `models`; with `create_indexes` their declared indexes are created.

    Call once per process at startup. A client created here is closed by `disconnect()`.
    """
    if isinstance(target, str):
        client: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(target)
        _clients.append(client)
    else:
        client = target
    db = client[database]
    registered = bind(db, models)
    if create_indexes:
        for model in registered:
            await model.sync_indexes()
    return db


def bind(database: AsyncDatabase[dict[str, Any]], models: Iterable[type[Document]]) -> list[type[Document]]:
    """Register `models` on an existing database without connecting; returns them."""
    registered = list(models)
    # Fakes in tests have no client; transactions then need `client=`.
    set_default_client(getattr(database, "client", None))
    for model in registered:
        _collections[model] = database[model.__bsonix_collection_name__]
    return registered


async def disconnect() -> None:
    """Close the clients `connect()` created and forget every registered model."""
    for client in _clients:
        await client.close()
    _clients.clear()
    _collections.clear()
    set_default_client(None)


def collection_of(model: type[Document], *, fallback: type[Document] | None = None) -> AsyncCollection[dict[str, Any]]:
    try:
        return _collections[model]
    except KeyError:
        if fallback is not None and fallback in _collections:
            return _collections[fallback]
        raise NotConnectedError(f"{model.__name__} is not registered: pass it to connect(models=[...])") from None
