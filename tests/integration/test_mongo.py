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
