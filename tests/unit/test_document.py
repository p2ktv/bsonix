from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, cast

import pytest

from bsonix import DocumentNotFound, DuplicateKeyError, Filter, NotConnectedError, ValidationError, bind, disconnect
from tests.fakes import FakeCollection, FakeDatabase
from tests.models import Config, Warn


@pytest.fixture
async def db() -> AsyncIterator[FakeDatabase]:
    fake = FakeDatabase()
    bind(cast("Any", fake), [Warn, Config])
    yield fake
    await disconnect()


def _warns(db: FakeDatabase) -> FakeCollection:
    return db["warns"]


async def test_insert_find_and_sort(db: FakeDatabase) -> None:
    for user, warns in [(1, 3), (2, 7), (3, 5)]:
        await Warn(guild=9, user=user, warns=warns).insert()
    top = await Warn.find(Warn.guild == 9, Warn.warns >= 4).sort(-Warn.warns).limit(1).to_list()
    assert [w.user for w in top] == [2]
    assert _warns(db).calls[-1] == (
        "find",
        ({"$and": [{"guild": 9}, {"warns": {"$gte": 4}}]},),
        {"sort": [("warns", -1)], "skip": 0, "limit": 1},
    )
    assert [w.user async for w in Warn.find(Warn.guild == 9).sort(Warn.user)] == [1, 2, 3]


async def test_insert_sets_pk_and_runs_hooks(db: FakeDatabase) -> None:
    w = await Warn(guild=1, user=2).insert()
    assert w.pk is not None
    assert w.saved == 1


async def test_find_one_get_count(db: FakeDatabase) -> None:
    w = await Warn(guild=1, user=2).insert()
    found = await Warn.find_one(Warn.user == 2)
    assert found is not None and found.pk == w.pk
    assert (await Warn.get(w.pk)).user == 2
    assert await Warn.count(Warn.guild == 1) == 1
    assert await Warn.find(Warn.guild == 1).count() == 1
    with pytest.raises(DocumentNotFound):
        await Warn.get("missing")


async def test_save_replaces_by_pk(db: FakeDatabase) -> None:
    w = await Warn(guild=1, user=2).insert()
    w.warns = 4
    await w.save()
    assert _warns(db).calls[-1][0] == "replace_one"
    assert (await Warn.get(w.pk)).warns == 4
    assert w.saved == 2


async def test_save_validates(db: FakeDatabase) -> None:
    w = await Warn(guild=1, user=2).insert()
    w.warns = -5
    with pytest.raises(ValidationError):
        await w.save()


async def test_async_hook_and_alias_pk(db: FakeDatabase) -> None:
    c = await Config(id="g1", prefix="?A").insert()
    assert c.pk == "g1"
    assert c.prefix == "?a"


async def test_delete(db: FakeDatabase) -> None:
    w = await Warn(guild=1, user=2).insert()
    assert await w.delete() is True
    assert await w.delete() is False
    await Warn.insert_many([Warn(guild=1, user=3), Warn(guild=2, user=4)])
    assert await Warn.delete_many(Warn.guild == 1) == 1
    with pytest.raises(ValueError, match="needs a filter"):
        await Warn.delete_many()
    assert await Warn.delete_many(Filter.raw({})) == 1


async def test_duplicate_key_is_wrapped(db: FakeDatabase) -> None:
    _warns(db).unique = ["user"]
    await Warn(guild=1, user=2).insert()
    with pytest.raises(DuplicateKeyError):
        await Warn(guild=1, user=2).insert()


async def test_sync_indexes(db: FakeDatabase) -> None:
    await Warn.sync_indexes()
    (method, (indexes,), _) = _warns(db).calls[-1]
    assert method == "create_indexes"
    specs = [
        (index.document["key"], index.document.get("unique"), index.document.get("expireAfterSeconds"))
        for index in indexes
    ]
    assert [(dict(key), unique, ttl) for key, unique, ttl in specs] == [
        ({"guild": 1, "user": 1}, True, None),
        ({"last": 1}, False, 90 * 86400),
        ({"guild": 1}, False, None),
    ]


async def test_unregistered_model() -> None:
    with pytest.raises(NotConnectedError):
        await Warn.count()
