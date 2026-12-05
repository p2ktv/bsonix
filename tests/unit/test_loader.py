from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any, cast

import pytest

from bsonix import DocumentNotFound, bind, disconnect
from bsonix.session import _current
from tests.fakes import FakeDatabase
from tests.models import Config, Warn


@pytest.fixture
async def db() -> AsyncIterator[FakeDatabase]:
    fake = FakeDatabase()
    bind(cast("Any", fake), [Warn, Config])
    for name in ("a", "b", "c"):
        await Config(id=name).insert()
    yield fake
    await disconnect()


def _finds(db: FakeDatabase) -> list[Any]:
    return [args[0] for method, args, _ in db["config"].calls if method in ("find", "find_one")]


async def test_concurrent_gets_share_one_query(db: FakeDatabase) -> None:
    a1, a2, b = await asyncio.gather(Config.get("a"), Config.get("a"), Config.get("b"))
    assert _finds(db) == [{"_id": {"$in": ["a", "b"]}}]
    assert (a1.id, a2.id, b.id) == ("a", "a", "b")
    # Same document, separate copies: changing one doesn't change the other.
    a1.prefix = "?"
    assert a2.prefix == "!"


async def test_missing_ids_raise_for_their_callers_only(db: FakeDatabase) -> None:
    results = await asyncio.gather(Config.get("a"), Config.get("zzz"), return_exceptions=True)
    assert isinstance(results[0], Config)
    assert isinstance(results[1], DocumentNotFound)


async def test_a_cancelled_caller_doesnt_cancel_the_others(db: FakeDatabase) -> None:
    first = asyncio.ensure_future(Config.get("c"))
    second = asyncio.ensure_future(Config.get("c"))
    await asyncio.sleep(0)
    first.cancel()
    assert (await second).id == "c"


async def test_transactions_query_on_their_own(db: FakeDatabase) -> None:
    token = _current.set(cast("Any", object()))
    try:
        await asyncio.gather(Config.get("a"), Config.get("b"))
    finally:
        _current.reset(token)
    assert _finds(db) == [{"_id": "a"}, {"_id": "b"}]


async def test_errors_reach_every_caller(db: FakeDatabase) -> None:
    def broken(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("down")

    db["config"].find = broken  # type: ignore[method-assign]
    results = await asyncio.gather(Config.get("a"), Config.get("b"), return_exceptions=True)
    assert all(isinstance(result, RuntimeError) for result in results)
