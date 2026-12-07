from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, cast

import pytest

from bsonix import MissingFieldError, ValidationError, bind, disconnect
from bsonix.update import compile_updates
from tests.fakes import FakeDatabase
from tests.models import Config, Reason, Warn


@pytest.fixture
async def db() -> AsyncIterator[FakeDatabase]:
    fake = FakeDatabase()
    bind(cast("Any", fake), [Warn, Config])
    yield fake
    await disconnect()


def test_nested_and_array_queries() -> None:
    assert (Warn.top.at(Reason.text) == "spam").query == {"top.text": "spam"}
    assert Warn.reasons.any(Reason.mod == 1, Reason.text.startswith("a")).query == {
        "reasons": {"$elemMatch": {"$and": [{"mod": 1}, {"text": {"$regex": "^a"}}]}}
    }
    assert Warn.reasons.contains(Reason(mod=1, text="x")).query == {"reasons": {"mod": 1, "text": "x"}}


def test_nested_updates_check_the_embedded_field() -> None:
    assert compile_updates(Warn, [Warn.top.at(Reason.text).set("ok")]) == {"$set": {"top.text": "ok"}}
    with pytest.raises(ValidationError) as info:
        compile_updates(Warn, [Warn.top.at(Reason.text).set("")])
    assert info.value.errors[0][0] == "top.text"
    with pytest.raises(ValueError, match="twice"):
        compile_updates(Warn, [Warn.top.set(None), Warn.top.at(Reason.mod).inc(1)])


async def test_select_loads_only_the_chosen_fields(db: FakeDatabase) -> None:
    await Warn(guild=1, user=2, warns=5, state="closed").insert()
    partial = await Warn.find(Warn.guild == 1).select(Warn.user, Warn.warns, Warn.saved).first()
    assert partial is not None
    assert db["warns"].projections[-1] == {"_id": 1, "user": 1, "warns": 1, "saved": 1}
    assert (partial.user, partial.warns) == (2, 5)
    # `state` has a default, but showing it would hide the stored "closed".
    with pytest.raises(MissingFieldError, match="select"):
        _ = partial.state
    partial.warns = 6
    await partial.save()
    stored = await Warn.find_one(Warn.guild == 1)
    assert stored is not None and (stored.warns, stored.state) == (6, "closed")
    # A field of an embedded document is projected as such; its document counts as loaded in part.
    await Warn.find().select(Warn.top.at(Reason.text)).to_list()
    assert db["warns"].projections[-1] == {"_id": 1, "top.text": 1}
