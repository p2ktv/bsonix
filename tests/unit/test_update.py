from __future__ import annotations

import datetime
from collections.abc import AsyncIterator
from typing import Any, cast

import pytest

from bsonix import DocumentNotFound, ValidationError, bind, disconnect
from bsonix.update import compile_updates
from tests.fakes import FakeDatabase
from tests.models import Config, Reason, Warn


@pytest.fixture
async def db() -> AsyncIterator[FakeDatabase]:
    fake = FakeDatabase()
    bind(cast("Any", fake), [Warn, Config])
    yield fake
    await disconnect()


def test_compile_merges_operators() -> None:
    now = datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)
    update = compile_updates(
        Warn,
        [Warn.warns.inc(2), Warn.last.max(now), Warn.state.set("closed"), Warn.reasons.push(Reason(mod=1, text="x"))],
    )
    assert update == {
        "$inc": {"warns": 2},
        "$max": {"last": now},
        "$set": {"state": "closed"},
        "$push": {"reasons": {"$each": [{"mod": 1, "text": "x"}]}},
    }


def test_compile_uses_the_db_key_and_runs_validators() -> None:
    assert compile_updates(Config, [Config.id.set("g")]) == {"$set": {"_id": "g"}}
    assert compile_updates(Warn, [Warn.warns.set(500)]) == {"$set": {"warns": 100}}


def test_compile_rejects_bad_values() -> None:
    with pytest.raises(ValidationError) as info:
        compile_updates(
            Warn,
            [
                Warn.warns.set(-1),
                Warn.state.set(cast("Any", "gone")),
                Warn.user.unset(),
                Warn.reasons.push(Reason.from_raw({"mod": 1, "text": ""})),
                Warn.saved.inc(cast("Any", "1")),
            ],
        )
    assert {path for path, _ in info.value.errors} == {"warns", "state", "user", "reasons[0].text", "saved"}


def test_compile_rejects_two_changes_of_one_field() -> None:
    with pytest.raises(ValueError, match="twice"):
        compile_updates(Warn, [Warn.warns.inc(1), Warn.warns.set(3)])
    with pytest.raises(ValueError, match="at least one"):
        compile_updates(Warn, [])


async def test_update_one_and_many(db: FakeDatabase) -> None:
    for user in (1, 2, 3):
        await Warn(guild=1, user=user).insert()
    assert await Warn.update_many(Warn.user >= 2, Warn.warns.inc(5)) == 2
    assert await Warn.update_one(Warn.user == 1, Warn.state.set("closed"))
    assert not await Warn.update_one(Warn.user == 9, Warn.state.set("closed"))
    assert sorted((w.user, w.warns, w.state) for w in await Warn.find().to_list()) == [
        (1, 0, "closed"),
        (2, 5, "open"),
        (3, 5, "open"),
    ]


async def test_upsert_fills_defaults_without_touching_pinned_fields(db: FakeDatabase) -> None:
    assert await Warn.update_one((Warn.guild == 1) & (Warn.user == 2), Warn.warns.inc(1), upsert=True)
    stored = await Warn.find_one(Warn.user == 2)
    assert stored is not None
    assert (stored.guild, stored.warns, stored.state, stored.reasons) == (1, 1, "open", [])
    _, (_, update), _ = db["warns"].calls[-2]
    assert "warns" not in update["$setOnInsert"] and "guild" not in update["$setOnInsert"]


async def test_find_one_and_update_returns_the_new_document(db: FakeDatabase) -> None:
    await Warn(guild=1, user=2).insert()
    updated = await Warn.find_one_and_update(Warn.user == 2, Warn.warns.inc(3))
    assert updated is not None and updated.warns == 3
    assert await Warn.find_one_and_update(Warn.user == 9, Warn.warns.inc(3)) is None


async def test_instance_update_loads_the_result(db: FakeDatabase) -> None:
    w = await Warn(guild=1, user=2).insert()
    await w.update(Warn.reasons.push(Reason(mod=1, text="a"), Reason(mod=2, text="b")), Warn.warns.inc(1))
    assert ([r.mod for r in w.reasons], w.warns) == ([1, 2], 1)
    await w.update(Warn.reasons.pull(Reason(mod=1, text="a")))
    assert [r.mod for r in w.reasons] == [2]
    with pytest.raises(DocumentNotFound):
        await Warn(guild=1, user=3).update(Warn.warns.inc(1))
