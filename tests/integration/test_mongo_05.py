# BSONIX_TEST_URI="mongodb://127.0.0.1:27027/?replicaSet=rs0" uv run pytest tests/integration
from __future__ import annotations

import datetime
import os
from collections.abc import AsyncIterator
from typing import Any, ClassVar
from uuid import uuid4

import pytest
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from bsonix import (
    AddToSet,
    Avg,
    Count,
    EmbeddedDocument,
    Field,
    Filter,
    Max,
    Push,
    Sum,
    Update,
    bind,
    connect,
    disconnect,
    field,
)
from tests.models import Reason, Warn
from tests.models_raw import WarnRaw

URI = os.environ.get("BSONIX_TEST_URI")
pytestmark = pytest.mark.skipif(URI is None, reason="BSONIX_TEST_URI is not set")


class PerGuild(EmbeddedDocument):
    guild: Field[int]
    total: Field[int]
    users: Field[int] = field(default=0)
    states: Field[list[str]] = field(default_factory=list)


class PerMod(EmbeddedDocument):
    mod: Field[int]
    texts: Field[list[str]]


class Summary(EmbeddedDocument):
    average: Field[float]
    most: Field[int]


class Pair(EmbeddedDocument):
    guild: Field[int]
    user: Field[int]
    count: Field[int] = field(key="n")


@pytest.fixture
async def db() -> AsyncIterator[AsyncDatabase[dict[str, Any]]]:
    assert URI is not None
    name = f"bsonix_test_{uuid4().hex[:8]}"
    database = await connect(URI, database=name, models=[Warn])
    for guild, user, warns, mods in [(1, 1, 3, [7]), (1, 2, 5, [7, 8]), (2, 3, 1, []), (2, 4, 0, [8])]:
        reasons = [Reason(mod=mod, text=f"by {mod}") for mod in mods]
        await Warn(
            guild=guild, user=user, warns=warns, reasons=reasons, state="closed" if user == 4 else "open"
        ).insert()
    yield database
    client: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(URI)
    await client.drop_database(name)
    await client.close()
    await disconnect()


async def test_group_into_a_declared_model(db: AsyncDatabase[dict[str, Any]]) -> None:
    rows = await (
        Warn.aggregate()
        .match(Warn.warns >= 0)
        .group(PerGuild, by=Warn.guild, total=Sum(Warn.warns), users=Count(), states=AddToSet(Warn.state))
        .sort(PerGuild.guild)
        .to_list()
    )
    assert [(r.guild, r.total, r.users) for r in rows] == [(1, 8, 2), (2, 1, 2)]
    assert sorted(rows[1].states) == ["closed", "open"]
    # Filters after the group are on the output model.
    big = (
        await Warn.aggregate().group(PerGuild, by=Warn.guild, total=Sum(Warn.warns)).match(PerGuild.total > 5).to_list()
    )
    assert [r.guild for r in big] == [1]


async def test_unwind_then_group(db: AsyncDatabase[dict[str, Any]]) -> None:
    rows = await (
        Warn.aggregate()
        .unwind(Warn.reasons)
        .group(PerMod, by={"mod": Warn.reasons.each(Reason.mod)}, texts=Push(Warn.reasons.each(Reason.text)))
        .sort(PerMod.mod)
        .to_list()
    )
    assert [(r.mod, r.texts) for r in rows] == [(7, ["by 7", "by 7"]), (8, ["by 8", "by 8"])]
    assert await Warn.count(Warn.reasons.each(Reason.mod) == 8) == 2


async def test_group_everything_and_several_keys(db: AsyncDatabase[dict[str, Any]]) -> None:
    summary = await Warn.aggregate().group(Summary, by=None, average=Avg(Warn.warns), most=Max(Warn.warns)).first()
    assert summary is not None and (summary.average, summary.most) == (2.25, 5)
    pairs = await Warn.aggregate().group(Pair, by={"guild": Warn.guild, "user": Warn.user}, count=Count()).to_list()
    assert sorted((p.guild, p.user, p.count) for p in pairs) == [(1, 1, 1), (1, 2, 1), (2, 3, 1), (2, 4, 1)]


async def test_count_raw_and_reshaped_reads(db: AsyncDatabase[dict[str, Any]]) -> None:
    assert await Warn.aggregate().match(Warn.guild == 1).count() == 2
    unwound = Warn.aggregate().unwind(Warn.reasons)
    assert len(await unwound.raw()) == 4
    with pytest.raises(TypeError, match="shape"):
        await unwound.to_list()


async def test_raw_reads(db: AsyncDatabase[dict[str, Any]]) -> None:
    docs = await Warn.find(Warn.guild == 1).sort(Warn.user).raw(WarnRaw)
    assert [doc["user"] for doc in docs] == [1, 2]
    assert docs[1].get("reasons", [])[1]["mod"] == 8
    assert all("_id" not in doc for doc in docs)
    picked = await Warn.find(Warn.guild == 1).select(Warn.user).raw()
    assert sorted(doc["user"] for doc in picked) == [1, 2] and all(set(doc) == {"user"} for doc in picked)


async def test_omit_none_against_mongodb(db: AsyncDatabase[dict[str, Any]]) -> None:
    from tests.unit.test_omit_none import Entry

    bind(db, [Entry])
    e = await Entry(id="a", last=datetime.datetime(2026, 1, 1)).insert()
    e.last = None
    await e.save()
    assert await Entry.count(Entry.last.exists(False)) == 1
    await Entry.update_one(Entry.id == "b", Entry.last.set(None), upsert=True)
    assert await db.entries.count_documents({"last": {"$exists": False}}) == 2
    assert await db.entries.count_documents({"last": None, "id": "a"}) == 1


async def test_sync_indexes_without_recreating(db: AsyncDatabase[dict[str, Any]]) -> None:
    await db.warns.drop_indexes()
    await db.warns.create_index("last", name="last_1")
    diff = await Warn.sync_indexes(recreate=False)
    assert len(diff.changed) == 1 and len(diff.missing) == 2
    info = await db.warns.index_information()
    assert "expireAfterSeconds" not in info["last_1"]
    assert "guild_1_user_1" in info


async def test_collection_ops(db: AsyncDatabase[dict[str, Any]]) -> None:
    assert sorted(await Warn.distinct(Warn.guild)) == [1, 2]
    assert sorted(await Warn.distinct(Warn.user, Warn.guild == 2)) == [3, 4]
    assert await Warn.delete_one(Warn.user == 4)
    assert not await Warn.delete_one(Warn.user == 4)
    gone = await Warn.find_one_and_delete(Warn.user == 3)
    assert gone is not None and gone.user == 3
    replacement = Warn(guild=9, user=1, warns=7)
    assert await Warn.replace_one(Warn.user == 1, replacement)
    stored = await Warn.find_one(Warn.user == 1)
    assert stored is not None and (stored.guild, stored.warns) == (9, 7)
    assert await Warn.replace_one(Warn.user == 99, Warn(guild=9, user=99), upsert=True)
    await Warn.update_one(Warn.user == 50, Warn.guild.set(5), Warn.warns.set_on_insert(3), upsert=True)
    await Warn.update_one(Warn.user == 50, Warn.guild.set(6), Warn.warns.set_on_insert(9), upsert=True)
    fresh = await Warn.find_one(Warn.user == 50)
    assert fresh is not None and (fresh.guild, fresh.warns) == (6, 3)
    await Warn.update_one(Warn.user == 2, Warn.reasons.pull_where(Reason.mod == 7))
    two = await Warn.find_one(Warn.user == 2)
    assert two is not None and [r.mod for r in two.reasons] == [8]


async def test_partial_unique_index(db: AsyncDatabase[dict[str, Any]]) -> None:
    from bsonix import Document, DuplicateKeyError, Index

    class Window(Document, collection="windows"):
        guild: Field[int]
        open: Field[bool] = field(default=True)

        class Meta:
            indexes: ClassVar[list[Index]] = [Index("guild", unique=True, partial=Filter.raw({"open": True}))]

    bind(db, [Window])
    assert not (await Window.sync_indexes()).clean
    assert (await Window.sync_indexes(dry_run=True)).clean
    await Window(guild=1, open=False).insert()
    await Window(guild=1, open=False).insert()
    await Window(guild=1).insert()
    with pytest.raises(DuplicateKeyError):
        await Window(guild=1).insert()


async def test_pipeline_updates(db: AsyncDatabase[dict[str, Any]]) -> None:
    bump = Update.pipeline({"$set": {"warns": {"$add": [{"$ifNull": ["$warns", 0]}, 2]}, "guild": 7}})
    assert await Warn.update_one(Warn.user == 70, bump, upsert=True)
    after = await Warn.find_one_and_update(Warn.user == 70, bump)
    assert after is not None and after.warns == 4
    async with Warn.bulk(ordered=False) as bulk:
        bulk.update_one(Warn.user == 70, bump)
        bulk.update_one(Warn.user == 71, bump, upsert=True)
    assert sorted(w.warns for w in await Warn.find(Warn.guild == 7).to_list()) == [2, 6]
