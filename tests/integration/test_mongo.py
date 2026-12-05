# Runs against a real server: BSONIX_TEST_URI=mongodb://localhost:27017 uv run pytest tests/integration
from __future__ import annotations

import os
from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from pymongo import AsyncMongoClient

from bsonix import DuplicateKeyError, connect, disconnect
from tests.models import Config, Reason, Warn

URI = os.environ.get("BSONIX_TEST_URI")
pytestmark = pytest.mark.skipif(URI is None, reason="BSONIX_TEST_URI is not set")


@pytest.fixture
async def database() -> AsyncIterator[str]:
    assert URI is not None
    name = f"bsonix_test_{uuid4().hex[:8]}"
    await connect(URI, database=name, models=[Warn, Config], create_indexes=True)
    yield name
    client: AsyncMongoClient[dict[str, object]] = AsyncMongoClient(URI)
    await client.drop_database(name)
    await client.close()
    await disconnect()


async def test_round_trip(database: str) -> None:
    w = await Warn(guild=1, user=2, reasons=[Reason(mod=3, text="spam")]).insert()
    loaded = await Warn.get(w.pk)
    assert loaded.reasons[0].text == "spam"
    loaded.warns = 4
    await loaded.save()
    assert (await Warn.get(w.pk)).warns == 4


async def test_queries(database: str) -> None:
    await Warn.insert_many([Warn(guild=1, user=user, warns=user) for user in range(1, 6)])
    top = await Warn.find(Warn.guild == 1, Warn.warns >= 3).sort(-Warn.warns).limit(2).to_list()
    assert [w.user for w in top] == [5, 4]
    assert await Warn.count((Warn.user == 1) | (Warn.user == 2)) == 2
    assert await Warn.delete_many(Warn.warns < 3) == 2


async def test_unique_index(database: str) -> None:
    await Warn(guild=1, user=2).insert()
    with pytest.raises(DuplicateKeyError):
        await Warn(guild=1, user=2).insert()


async def test_alias_primary_key(database: str) -> None:
    await Config(id="g1").insert()
    assert (await Config.get("g1")).prefix == "!"


async def test_update_operators(database: str) -> None:
    w = await Warn(guild=1, user=2).insert()
    await w.update(
        Warn.warns.inc(2),
        Warn.reasons.push(Reason(mod=1, text="a"), Reason(mod=2, text="b")),
        Warn.state.set("closed"),
    )
    assert (w.warns, [r.mod for r in w.reasons], w.state) == (2, [1, 2], "closed")
    await w.update(Warn.reasons.pull(Reason(mod=1, text="a")), Warn.top.unset())
    assert [r.mod for r in w.reasons] == [2]
    assert await Warn.update_many(Warn.guild == 1, Warn.warns.inc(1)) == 1


async def test_upsert_creates_a_complete_document(database: str) -> None:
    assert await Warn.update_one((Warn.guild == 5) & (Warn.user == 6), Warn.warns.inc(1), upsert=True)
    stored = await Warn.find_one(Warn.guild == 5)
    assert stored is not None
    assert (stored.user, stored.warns, stored.state, stored.reasons) == (6, 1, "open", [])
    stored.validate()


async def test_save_keeps_concurrent_updates(database: str) -> None:
    w = await Warn(guild=1, user=2).insert()
    await Warn.update_one(Warn.user == 2, Warn.state.set("closed"))
    w.warns = 7
    w.reasons.append(Reason(mod=1, text="a"))
    await w.save()
    stored = await Warn.get(w.pk)
    assert (stored.state, stored.warns, len(stored.reasons)) == ("closed", 7, 1)
