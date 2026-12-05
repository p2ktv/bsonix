from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, cast

import pytest

from bsonix import (
    DocumentNotFound,
    DuplicateKeyError,
    Filter,
    NotConnectedError,
    ValidationError,
    bind,
    disconnect,
    index_diff,
)
from tests.fakes import FakeCollection, FakeDatabase
from tests.models import Config, Reason, Warn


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


async def test_save_writes_only_changed_fields(db: FakeDatabase) -> None:
    w = await Warn(guild=1, user=2).insert()
    w.warns = 4
    await w.save()
    assert _warns(db).calls[-1] == (
        "update_one",
        ({"_id": w.pk}, {"$set": {"warns": 4, "saved": 2}}),
        {"upsert": False},
    )
    assert (await Warn.get(w.pk)).warns == 4


async def test_save_keeps_concurrent_changes_to_other_fields(db: FakeDatabase) -> None:
    w = await Warn(guild=1, user=2).insert()
    other = await Warn.get(w.pk)
    other.state = "closed"
    await other.save()
    w.warns = 9
    await w.save()
    stored = await Warn.get(w.pk)
    assert (stored.state, stored.warns) == ("closed", 9)


async def test_save_writes_lists_changed_in_place(db: FakeDatabase) -> None:
    w = await Warn(guild=1, user=2).insert()
    loaded = await Warn.get(w.pk)
    loaded.reasons.append(Reason(mod=1, text="spam"))
    await loaded.save()
    assert [r.text for r in (await Warn.get(w.pk)).reasons] == ["spam"]


async def test_save_without_changes_only_runs_hooks(db: FakeDatabase) -> None:
    await Config(id="g").insert()
    loaded = await Config.get("g")
    calls = len(db["config"].calls)
    await loaded.save()
    assert len(db["config"].calls) == calls


async def test_save_of_a_new_document_with_an_id_upserts(db: FakeDatabase) -> None:
    await Config(id="g", prefix="?").save()
    assert db["config"].calls[-1][0] == "replace_one"
    assert (await Config.get("g")).prefix == "?"


async def test_save_after_delete_raises(db: FakeDatabase) -> None:
    w = await Warn(guild=1, user=2).insert()
    await Warn.delete_many(Warn.guild == 1)
    w.warns = 1
    with pytest.raises(DocumentNotFound):
        await w.save()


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


async def test_index_diff_and_dry_run(db: FakeDatabase) -> None:
    await Warn.sync_indexes()
    assert (await index_diff(Warn)).clean
    _warns(db).indexes["old_1"] = {"key": [("old", 1)]}
    _warns(db).indexes["last_1"]["expireAfterSeconds"] = 60
    del _warns(db).indexes["guild_1"]

    diff = await Warn.sync_indexes(dry_run=True)
    assert diff.describe() == ["+ guild_1", "~ last_1", "- old_1"]
    assert "guild_1" not in _warns(db).indexes

    await Warn.sync_indexes(drop_extra=True)
    assert (await index_diff(Warn)).clean
