# Transactions, change streams and migrations need a replica set:
# BSONIX_TEST_URI="mongodb://127.0.0.1:27027/?replicaSet=rs0" uv run pytest tests/integration
from __future__ import annotations

import asyncio
import datetime
import os
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import pytest
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from bsonix import (
    Change,
    DuplicateKeyError,
    MigrationLockedError,
    Migrations,
    Update,
    cli,
    connect,
    disconnect,
    run_in_transaction,
    transaction,
)
from tests.models import Config, Reason, Warn

URI = os.environ.get("BSONIX_TEST_URI")
pytestmark = pytest.mark.skipif(URI is None, reason="BSONIX_TEST_URI is not set")


@pytest.fixture
async def db() -> AsyncIterator[AsyncDatabase[dict[str, Any]]]:
    assert URI is not None
    name = f"bsonix_test_{uuid4().hex[:8]}"
    database = await connect(URI, database=name, models=[Warn, Config], create_indexes=True)
    yield database
    client: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(URI)
    await client.drop_database(name)
    await client.close()
    await disconnect()


async def test_transaction_commits_and_aborts(db: AsyncDatabase[dict[str, Any]]) -> None:
    async with transaction():
        await Warn(guild=1, user=1).insert()
        await Config(id="g").insert()
        # Outside the transaction the insert isn't visible yet.
        outside: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(URI)
        assert await outside[db.name]["warns"].count_documents({}) == 0
        await outside.close()
    assert await Warn.count() == 1

    with pytest.raises(RuntimeError):
        async with transaction():
            await Warn(guild=1, user=2).insert()
            async with transaction():  # joins the outer one
                await Config(id="h").insert()
            raise RuntimeError
    assert (await Warn.count(), await Config.count()) == (1, 1)


async def test_run_in_transaction_returns_the_result(db: AsyncDatabase[dict[str, Any]]) -> None:
    async def move() -> int:
        await Warn(guild=1, user=3).insert()
        return await Warn.count()

    assert await run_in_transaction(move) == 1


async def test_watch_delivers_typed_changes(db: AsyncDatabase[dict[str, Any]]) -> None:
    received: list[Change[Warn]] = []
    started = asyncio.Event()

    async def listen() -> None:
        async with Warn.watch(Warn.guild == 1, operations=["insert", "update"]) as stream:
            started.set()
            async for change in stream:
                received.append(change)
                if len(received) == 2:
                    return

    task = asyncio.create_task(listen())
    await started.wait()
    await asyncio.sleep(0.5)  # the stream opens on the first iteration
    w = await Warn(guild=1, user=1).insert()
    await Warn(guild=2, user=1).insert()
    await w.update(Warn.warns.inc(2))
    await asyncio.wait_for(task, timeout=10)
    assert [(c.operation, c.pk) for c in received] == [("insert", w.pk), ("update", w.pk)]
    assert received[1].document is not None and received[1].document.warns == 2
    assert dict(received[1].updated) == {"warns": 2}


async def test_watch_with_before_delivers_pre_images(db: AsyncDatabase[dict[str, Any]]) -> None:
    if "warns" not in await db.list_collection_names():
        await db.create_collection("warns")
    await db.command({"collMod": "warns", "changeStreamPreAndPostImages": {"enabled": True}})
    w = await Warn(guild=1, user=1, warns=1).insert()
    received: list[Change[Warn]] = []
    started = asyncio.Event()

    async def listen() -> None:
        async with Warn.watch(operations=["update", "delete"], before=True) as stream:
            started.set()
            async for change in stream:
                received.append(change)
                if len(received) == 2:
                    return

    task = asyncio.create_task(listen())
    await started.wait()
    await asyncio.sleep(0.5)
    await w.update(Warn.warns.inc(2))
    await Warn.delete_many(Warn.guild == 1)
    await asyncio.wait_for(task, timeout=10)
    assert [c.operation for c in received] == ["update", "delete"]
    assert received[0].before is not None and received[0].before.warns == 1
    assert received[1].before is not None and received[1].before.warns == 3


async def test_array_filters_change_every_matching_item(db: AsyncDatabase[dict[str, Any]]) -> None:
    await db["warns"].insert_one({"guild": 1, "user": 1, "reasons": [{"mod": 1}, {"mod": 2}, {"mod": 1}]})
    assert await Warn.update_one(
        Warn.guild == 1, Update.raw({"$set": {"reasons.$[r].seen": True}}), array_filters=[{"r.mod": 1}]
    )
    raw = await db["warns"].find_one({"guild": 1})
    assert raw is not None
    assert [item.get("seen") for item in raw["reasons"]] == [True, None, True]
    changed = await Warn.update_many(
        Warn.guild == 1, Update.raw({"$unset": {"reasons.$[r].seen": ""}}), array_filters=[{"r.seen": True}]
    )
    assert changed == 1


async def test_migrations_run_once_across_processes(db: AsyncDatabase[dict[str, Any]]) -> None:
    runs: list[int] = []

    def make() -> Migrations:
        migrations = Migrations()

        @migrations.step(1, "seed")
        async def _(database: AsyncDatabase[dict[str, Any]]) -> None:
            runs.append(1)
            await asyncio.sleep(0.3)
            await database.warns.insert_one({"guild": 1, "user": 1})

        @migrations.step(2, "bump")
        async def _(database: AsyncDatabase[dict[str, Any]]) -> None:
            runs.append(2)
            await database.warns.update_many({}, {"$set": {"warns": 5}})

        return migrations

    first, second = await asyncio.gather(make().apply(db), make().apply(db))
    assert sorted(m.version for m in [*first, *second]) == [1, 2]
    assert runs == [1, 2]
    assert await make().pending(db) == []
    assert (await Warn.find_one(Warn.user == 1)) is not None

    blocked = Migrations()
    await db.bsonix_migrations.insert_one(
        {"_id": "lock", "owner": "other", "until": datetime.datetime.now(datetime.UTC) + datetime.timedelta(hours=1)}
    )
    with pytest.raises(MigrationLockedError):
        await blocked.apply(db, wait=0.6)


async def test_bulk_select_and_nested_updates(db: AsyncDatabase[dict[str, Any]]) -> None:
    async with Warn.bulk() as bulk:
        for user in range(5):
            bulk.insert(Warn(guild=1, user=user))
        bulk.update_many(Warn.user >= 3, Warn.warns.inc(2))
        bulk.delete_one(Warn.user == 0)
        bulk.update_one((Warn.guild == 2) & (Warn.user == 9), Warn.warns.inc(1), upsert=True)
    assert await Warn.count() == 5
    again = Warn.bulk(ordered=False)
    again.update_one((Warn.guild == 2) & (Warn.user == 9), Warn.warns.inc(1), upsert=True)
    again.update_one((Warn.guild == 2) & (Warn.user == 10), Warn.warns.inc(1), upsert=True)
    assert (await again.execute()).upserted_at == frozenset({1})
    await Warn.delete_one(Warn.user == 10)
    assert [w.warns for w in await Warn.find(Warn.guild == 1).sort(Warn.user).to_list()] == [0, 0, 2, 2]

    await Warn.update_one(Warn.user == 1, Warn.top.set(Reason(mod=1, text="a")))
    await Warn.update_one(Warn.user == 1, Warn.top.at(Reason.text).set("b"), Warn.reasons.push(Reason(mod=2, text="c")))
    found = await Warn.find_one(Warn.top.at(Reason.text) == "b", Warn.reasons.any(Reason.mod == 2))
    assert found is not None and found.user == 1

    partial = await Warn.find(Warn.user == 1).select(Warn.warns, Warn.saved).first()
    assert partial is not None
    partial.warns = 9
    await partial.save()
    stored = await Warn.find_one(Warn.user == 1)
    assert stored is not None and (stored.warns, stored.top) == (9, Reason(mod=1, text="b"))

    with pytest.raises(DuplicateKeyError):
        async with Warn.bulk() as bulk:
            bulk.insert(Warn(guild=1, user=1))


async def test_cli_maintains_indexes_migrations_and_versions(
    db: AsyncDatabase[dict[str, Any]], capsys: pytest.CaptureFixture[str]
) -> None:
    assert URI is not None
    base = ["--uri", URI, "--database", db.name]
    # The CLI runs its own event loop (hence the thread) and connects itself; the registry is global.
    await disconnect()

    assert await asyncio.to_thread(cli.main, [*base, "indexes", "tests.models:Note"]) == 1
    assert "+ " in capsys.readouterr().out
    assert await asyncio.to_thread(cli.main, [*base, "indexes", "tests.models:Note", "--apply"]) == 0
    assert await asyncio.to_thread(cli.main, [*base, "indexes", "tests.models:Note"]) == 0

    assert await asyncio.to_thread(cli.main, [*base, "migrate", "tests.cli_targets", "--dry-run"]) == 0
    assert "1 migration(s) pending" in capsys.readouterr().out
    assert await asyncio.to_thread(cli.main, [*base, "migrate", "tests.cli_targets"]) == 0
    assert await asyncio.to_thread(cli.main, [*base, "upgrade", "tests.models:Note", "--dry-run"]) == 0
    assert "Note: 1 document(s) outdated" in capsys.readouterr().out
    assert await asyncio.to_thread(cli.main, [*base, "upgrade", "tests.models:Note"]) == 0
    assert "Note: 1 document(s) upgraded" in capsys.readouterr().out

    client: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(URI)
    stored = await client[db.name].notes.find_one({}, {"_id": 0})
    await client.close()
    assert stored == {"text": "from v0", "tags": [], "_v": 2}
    assert await asyncio.to_thread(cli.main, [*base, "indexes", "tests.nowhere"]) == 2


async def test_coalesced_gets_decode_raw_bson(db: AsyncDatabase[dict[str, Any]]) -> None:
    warns = [await Warn(guild=1, user=user, reasons=[Reason(mod=1, text="a")]).insert() for user in range(3)]
    loaded = await asyncio.gather(*(Warn.get(w.pk) for w in [*warns, warns[0]]))
    assert [w.user for w in loaded] == [0, 1, 2, 0]
    assert loaded[0] is not loaded[3] and loaded[0].to_raw() is not loaded[3].to_raw()
    assert loaded[0].reasons[0].text == "a"
    assert isinstance(loaded[0].to_raw(), dict)
