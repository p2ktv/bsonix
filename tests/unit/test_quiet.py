from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
from pymongo import AsyncMongoClient
from pymongo.errors import DuplicateKeyError as PyMongoDuplicateKeyError
from pymongo.errors import PyMongoError, ServerSelectionTimeoutError

from bsonix import Count, Document, EmbeddedDocument, Field, bind, disconnect, field, on_error, raising
from bsonix import quiet as quiet_module


class Note(Document, collection="notes", errors="quiet"):
    guild: Field[int]
    text: Field[str] = field(default="")


class Loud(Document, collection="loud"):
    guild: Field[int]


class PerGuild(EmbeddedDocument):
    guild: Field[int]
    notes: Field[int]


@pytest.fixture
async def unreachable() -> AsyncIterator[None]:
    # Nothing listens on port 1: every call fails with a server selection timeout.
    client: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient("mongodb://127.0.0.1:1", serverSelectionTimeoutMS=50)
    bind(client["bsonix_quiet"], [Note, Loud])
    yield
    await disconnect()
    await client.close()


@pytest.fixture
def reported() -> Iterator[list[tuple[str, str]]]:
    seen: list[tuple[str, str]] = []

    def listener(model: type[Document], operation: str, error: PyMongoError) -> None:
        seen.append((model.__name__, operation))

    on_error(listener)
    yield seen
    quiet_module._listeners.remove(listener)


async def test_quiet_model_returns_empty_results(unreachable: None, reported: list[tuple[str, str]]) -> None:
    note = Note(guild=1)
    assert await note.insert() is note
    assert await Note.find(Note.guild == 1).to_list() == []
    assert await Note.find(Note.guild == 1).first() is None
    assert await Note.find(Note.guild == 1).raw() == []
    assert await Note.find(Note.guild == 1).count() == 0
    assert [n async for n in Note.find(Note.guild == 1)] == []
    assert await Note.find_one(Note.guild == 1) is None
    assert await Note.count(Note.guild == 1) == 0
    assert await Note.update_one(Note.guild == 1, Note.text.set("x")) is False
    assert await Note.update_many(Note.guild == 1, Note.text.set("x")) == 0
    assert await Note.delete_many(Note.guild == 1) == 0
    assert await Note.find_one_and_update(Note.guild == 1, Note.text.set("x")) is None
    assert await Note.distinct(Note.text) == []
    async with Note.bulk() as bulk:
        bulk.update_one(Note.guild == 1, Note.text.set("x"))
    grouped = Note.aggregate().group(PerGuild, by=Note.guild, notes=Count())
    assert await grouped.to_list() == []
    assert await grouped.count() == 0
    assert [row async for row in grouped] == []
    assert ("Note", "update_one") in reported
    assert all(model == "Note" for model, _ in reported)


async def test_raising_and_default_models_raise(unreachable: None) -> None:
    with raising(), pytest.raises(ServerSelectionTimeoutError):
        await Note.find(Note.guild == 1).to_list()
    with pytest.raises(ServerSelectionTimeoutError):
        await Loud.find(Loud.guild == 1).to_list()


def test_duplicate_keys_and_transactions_always_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    timeout = ServerSelectionTimeoutError("down")
    assert quiet_module.swallows(Note, timeout)
    assert not quiet_module.swallows(Note, PyMongoDuplicateKeyError("dup"))
    assert not quiet_module.swallows(Loud, timeout)
    monkeypatch.setattr(quiet_module, "current_session", lambda: object())
    assert not quiet_module.swallows(Note, timeout)
