from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, cast

import pytest

from bsonix import Change, bind, disconnect
from bsonix.changes import change_pipeline
from bsonix.session import _current
from tests.fakes import FakeDatabase
from tests.models import Config, Warn


@pytest.fixture
async def db() -> AsyncIterator[FakeDatabase]:
    fake = FakeDatabase()
    bind(cast("Any", fake), [Warn, Config])
    yield fake
    await disconnect()


async def test_operations_join_the_current_session(db: FakeDatabase) -> None:
    session = object()
    token = _current.set(cast("Any", session))
    try:
        w = await Warn(guild=1, user=2).insert()
        w.warns = 1
        await w.save()
        await Warn.find(Warn.guild == 1).to_list()
        await Warn.update_many(Warn.guild == 1, Warn.warns.inc(1))
    finally:
        _current.reset(token)
    await Warn.count()
    assert [method for method, used in db["warns"].sessions if used is session] == [
        "insert_one",
        "update_one",
        "find",
        "update_many",
    ]
    assert len(db["warns"].sessions) == 4


def test_change_pipeline_filters_the_document_after_the_change() -> None:
    query = ((Warn.guild == 1) | (Warn.warns > 3)).query
    assert change_pipeline(query, ["insert", "update"]) == [
        {
            "$match": {
                "$or": [{"fullDocument.guild": 1}, {"fullDocument.warns": {"$gt": 3}}],
                "operationType": {"$in": ["insert", "update"]},
            }
        }
    ]
    assert change_pipeline({}, None) == []
    with pytest.raises(ValueError, match=r"\$where"):
        change_pipeline({"$where": "1"}, None)


async def test_watch_builds_typed_changes(db: FakeDatabase) -> None:
    db["warns"].events = [
        {
            "_id": {"_data": "1"},
            "operationType": "update",
            "documentKey": {"_id": 7},
            "fullDocument": {"_id": 7, "guild": 1, "user": 2, "warns": 3},
            "updateDescription": {"updatedFields": {"warns": 3}, "removedFields": ["top"]},
        },
        {"_id": {"_data": "2"}, "operationType": "drop"},
        {"_id": {"_data": "3"}, "operationType": "delete", "documentKey": {"_id": 7}},
        {"_id": {"_data": "4"}, "operationType": "invalidate"},
        {"_id": {"_data": "5"}, "operationType": "insert", "documentKey": {"_id": 8}},
    ]
    async with Warn.watch(Warn.guild == 1) as stream:
        changes: list[Change[Warn]] = [change async for change in stream]
    assert [(c.operation, c.pk) for c in changes] == [("update", 7), ("delete", 7)]
    first = changes[0]
    assert first.document is not None and first.document.warns == 3
    assert (dict(first.updated), first.removed, dict(first.token)) == ({"warns": 3}, ("top",), {"_data": "1"})
    assert changes[1].document is None
    assert db["warns"].watched == [([{"$match": {"fullDocument.guild": 1}}], {"full_document": "updateLookup"})]
    assert first.before is None


async def test_watch_with_before_delivers_the_previous_document(db: FakeDatabase) -> None:
    db["warns"].events = [
        {
            "_id": {"_data": "1"},
            "operationType": "delete",
            "documentKey": {"_id": 7},
            "fullDocumentBeforeChange": {"_id": 7, "guild": 1, "user": 2, "warns": 3},
        },
    ]
    async with Warn.watch(before=True) as stream:
        changes: list[Change[Warn]] = [change async for change in stream]
    assert changes[0].document is None
    assert changes[0].before is not None and changes[0].before.warns == 3
    assert db["warns"].watched == [([], {"full_document": "updateLookup", "full_document_before_change": "required"})]
