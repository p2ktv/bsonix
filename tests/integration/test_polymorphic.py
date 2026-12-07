# Runs against a real server: BSONIX_TEST_URI=mongodb://localhost:27017 uv run pytest tests/integration
from __future__ import annotations

import os
from collections.abc import AsyncIterator
from typing import ClassVar, Literal
from uuid import uuid4

import pytest
from pymongo import AsyncMongoClient

from bsonix import Document, DocumentNotFound, DuplicateKeyError, Field, Index, connect, disconnect, field, raw_type
from bsonix.raw import raw_fields, raw_name

URI = os.environ.get("BSONIX_TEST_URI")
pytestmark = pytest.mark.skipif(URI is None, reason="BSONIX_TEST_URI is not set")


class Record(Document, collection="records", tag_field="kind"):
    session: Field[str]
    seq: Field[int]

    class Meta:
        indexes: ClassVar[list[Index]] = [Index("session", "seq", unique=True)]


class Note(Record, tag="note"):
    msg: Field[str]


class Call(Record, tag="call"):
    name: Field[str]
    ms: Field[int] = field(default=0)

    class Meta(Record.Meta):
        indexes: ClassVar[list[Index]] = [Index("name")]
        raw_name = "CallRecord"


class Event(Document, collection="events", tag_field="type"):
    # Declared to read and filter on it; the default only shows on documents of no variant.
    type: Field[str] = field(default="", required=True)


class Join(Event, tag="join"):
    user: Field[int]


@pytest.fixture
async def database() -> AsyncIterator[str]:
    assert URI is not None
    name = f"bsonix_test_{uuid4().hex[:8]}"
    # Only the bases are registered: variants use their collection.
    await connect(URI, database=name, models=[Record, Event], create_indexes=True)
    yield name
    client: AsyncMongoClient[dict[str, object]] = AsyncMongoClient(URI)
    await client.drop_database(name)
    await client.close()
    await disconnect()


async def test_reads_through_the_base_build_variants(database: str) -> None:
    await Note(session="s", seq=1, msg="hi").insert()
    await Call(session="s", seq=2, name="ban").insert()
    await Record.__bsonix_collection__().insert_one({"session": "s", "seq": 3, "kind": "future"})

    found = await Record.find(Record.session == "s").sort(Record.seq).to_list()
    assert [type(r) for r in found] == [Note, Call, Record]
    first = found[0]
    assert isinstance(first, Note) and first.msg == "hi"
    assert isinstance(await Record.find_one(Record.seq == 2), Call)
    partial = await Record.find(Record.seq == 1).select(Record.seq).first()
    assert isinstance(partial, Note)
    assert [type(r) for r in await Record.aggregate().match(Record.seq <= 2).to_list()] == [Note, Call]


async def test_variants_only_see_their_own_documents(database: str) -> None:
    note = await Note(session="s", seq=1, msg="a").insert()
    await Call(session="s", seq=2, name="ban").insert()

    assert await Note.count() == 1 and await Call.count() == 1 and await Record.count() == 2
    assert [n.seq for n in await Note.find().to_list()] == [1]
    assert await Call.find_one(Call.seq == 1) is None
    assert not await Call.update_one(Call.seq == 1, Call.ms.set(5))
    assert await Call.delete_many(Call.session == "s") == 1
    assert await Record.count() == 1
    assert await Note.distinct(Note.seq) == [1]
    with pytest.raises(DocumentNotFound):
        await Call.get(note.pk)
    assert isinstance(await Record.get(note.pk), Note)


async def test_upserts_and_bulk_writes_keep_the_tag(database: str) -> None:
    assert await Call.update_one((Call.session == "s") & (Call.seq == 1), Call.ms.set(3), upsert=True)
    stored = await Record.__bsonix_collection__().find_one({"seq": 1})
    assert stored is not None and (stored["kind"], stored["ms"]) == ("call", 3)
    async with Note.bulk() as bulk:
        bulk.insert(Note(session="s", seq=2, msg="x"))
        bulk.delete_many(Note.session == "s")
    assert [type(r) for r in await Record.find().to_list()] == [Call]


async def test_insert_many_reports_duplicates_and_keeps_the_rest(database: str) -> None:
    await Note(session="s", seq=1, msg="first").insert()
    batch: list[Record] = [Note(session="s", seq=1, msg="again"), Call(session="s", seq=2, name="ban")]
    with pytest.raises(DuplicateKeyError):
        await Record.insert_many(batch)
    assert [type(r) for r in await Record.find().sort(Record.seq).to_list()] == [Note, Call]
    # The inserted one counts as stored: saving it again writes nothing new.
    call = batch[1]
    assert isinstance(call, Call)
    call.ms = 4
    await call.save()
    stored = await Call.find_one(Call.seq == 2)
    assert await Record.count() == 2 and stored is not None and stored.ms == 4


async def test_indexes_of_the_whole_family_are_created(database: str) -> None:
    info = await Record.__bsonix_collection__().index_information()
    assert {"session_1_seq_1", "name_1"} <= set(info)
    assert Note.declared_indexes() == Record.declared_indexes()


async def test_a_declared_tag_field_is_filled_in(database: str) -> None:
    join = await Join(user=5).insert()
    assert join.type == "join"
    with pytest.raises(ValueError, match="always 'join'"):
        Join(type="leave", user=5)
    assert await Event.find(Event.type == "join").count() == 1


def test_raw_shapes_name_the_tag() -> None:
    assert {key: tp for key, tp, _ in raw_fields(Note)}["kind"] == Literal["note"]
    assert {key: tp for key, tp, _ in raw_fields(Record)}["kind"] is str
    assert "kind" in raw_type(Call).__annotations__
    # A variant's shape is named by its own `Meta` only.
    assert (raw_name(Record), raw_name(Note), raw_name(Call)) == ("RecordRaw", "NoteRaw", "CallRecord")


def test_declaration_errors() -> None:
    with pytest.raises(TypeError, match="needs a base class"):

        class Lonely(Document, tag="x"):  # pyright: ignore[reportUnusedClass]
            pass

    with pytest.raises(TypeError, match="taken by Note"):

        class Again(Record, tag="note"):  # pyright: ignore[reportUnusedClass]
            pass

    with pytest.raises(TypeError, match="can't name another"):

        class Elsewhere(Record, collection="other", tag="other"):  # pyright: ignore[reportUnusedClass]
            pass
