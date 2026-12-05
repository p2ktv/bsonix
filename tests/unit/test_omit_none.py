from __future__ import annotations

import datetime
import typing
from collections.abc import AsyncIterator
from typing import Any, cast

import pytest

from bsonix import Document, Field, bind, disconnect, field, json_schema, raw_type, render_raw_module
from bsonix.update import compile_updates
from tests.fakes import FakeDatabase


class Entry(Document, collection="entries"):
    id: Field[str]
    last: Field[datetime.datetime | None] = field(default=None, omit_none=True)
    note: Field[str | None] = field(default=None)


@pytest.fixture
async def db() -> AsyncIterator[FakeDatabase]:
    fake = FakeDatabase()
    bind(cast("Any", fake), [Entry])
    yield fake
    await disconnect()


def test_none_is_never_stored() -> None:
    e = Entry(id="a")
    assert e.to_raw() == {"id": "a", "note": None}
    assert e.last is None
    when = datetime.datetime(2026, 1, 1)
    e.last = when
    assert e.to_raw()["last"] == when
    e.last = None
    assert "last" not in e.to_raw()


def test_reading_a_missing_key_changes_nothing() -> None:
    e = Entry.from_raw({"_id": 1, "id": "a"})
    assert e.last is None
    assert e._changed is None and "last" not in e.to_raw()


async def test_save_unsets_and_updates_unset(db: FakeDatabase) -> None:
    e = Entry.from_raw({"_id": 1, "id": "a", "last": datetime.datetime(2026, 1, 1)})
    await db["entries"].insert_one(e.to_raw().copy())
    e.last = None
    await e.save()
    method, args, _ = db["entries"].calls[-1]
    assert (method, args[1]) == ("update_one", {"$unset": {"last": ""}})
    assert compile_updates(Entry, [Entry.last.set(None)]) == {"$unset": {"last": ""}}
    assert compile_updates(Entry, [Entry.note.set(None)]) == {"$set": {"note": None}}


async def test_upserts_dont_insert_none(db: FakeDatabase) -> None:
    await Entry.update_one(Entry.id == "b", Entry.note.set("x"), upsert=True)
    stored = db["entries"].docs[0]
    assert "last" not in stored


def test_shapes_drop_none() -> None:
    hints = typing.get_type_hints(raw_type(Entry))
    assert hints["last"] is datetime.datetime
    assert hints["note"] == str | None
    assert "    last: NotRequired[datetime.datetime]" in render_raw_module([Entry])
    assert json_schema(Entry)["properties"]["last"] == {"type": "string", "format": "date-time", "x-bson": "date"}


def test_needs_a_none_default() -> None:
    with pytest.raises(TypeError, match="default=None"):
        field(default=1, omit_none=True)
