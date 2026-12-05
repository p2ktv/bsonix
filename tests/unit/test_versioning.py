from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, cast

import pytest

from bsonix import BsonixError, Document, Field, bind, disconnect, migrate
from tests.fakes import FakeDatabase
from tests.models import Note


@pytest.fixture
async def db() -> AsyncIterator[FakeDatabase]:
    fake = FakeDatabase()
    bind(cast("Any", fake), [Note])
    yield fake
    await disconnect()


def test_new_documents_store_the_version() -> None:
    assert Note(text="x").to_raw() == {"text": "x", "tags": [], "_v": 2}


def test_reads_upgrade_old_documents() -> None:
    note = Note.from_raw({"_id": 1, "body": "old"})
    assert (note.text, note.tags, note.to_raw()["_v"]) == ("old", [], 2)
    assert Note.from_raw({"_id": 1, "text": "new", "tags": ["a"], "_v": 1}).tags == ["a"]


async def test_save_writes_an_upgraded_document_whole(db: FakeDatabase) -> None:
    db["notes"].docs.append({"_id": 1, "body": "old"})
    note = await Note.get(1)
    await note.save()
    assert db["notes"].calls[-1][0] == "replace_one"
    assert db["notes"].docs == [{"_id": 1, "text": "old", "tags": [], "_v": 2}]


def test_newer_documents_are_refused() -> None:
    with pytest.raises(BsonixError, match="newer"):
        Note.from_raw({"_id": 1, "text": "x", "_v": 3})


def test_a_missing_step_is_reported() -> None:
    class Broken(Document):
        name: Field[str]

        class Meta:
            version = 2

        @migrate(0)
        @staticmethod
        def _first(raw: dict[str, Any]) -> None:
            pass

    with pytest.raises(TypeError, match=r"\[1\]"):
        Broken.from_raw({"name": "x"})
