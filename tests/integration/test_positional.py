# Runs against a real server: BSONIX_TEST_URI=mongodb://localhost:27017 uv run pytest tests/integration
from __future__ import annotations

import os
from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from pymongo import AsyncMongoClient

from bsonix import Document, EmbeddedDocument, Field, MissingFieldError, ValidationError, connect, disconnect, field
from tests.models import Reason, Warn

URI = os.environ.get("BSONIX_TEST_URI")
pytestmark = pytest.mark.skipif(URI is None, reason="BSONIX_TEST_URI is not set")


class Rule(EmbeddedDocument):
    id: Field[str]
    runs: Field[int] = field(default=0)


class Settings(EmbeddedDocument):
    rules: Field[list[Rule]] = field(default_factory=list)
    name: Field[str] = field(default="")


class Guild(Document, collection="positional_guilds"):
    gid: Field[int]
    settings: Field[Settings] = field(default_factory=lambda: Settings())


@pytest.fixture
async def database() -> AsyncIterator[str]:
    assert URI is not None
    name = f"bsonix_test_{uuid4().hex[:8]}"
    await connect(URI, database=name, models=[Warn, Guild])
    await Warn(guild=1, user=1, reasons=[Reason(mod=7, text="a"), Reason(mod=8, text="b")]).insert()
    await Guild(gid=1, settings=Settings(name="g", rules=[Rule(id="r1"), Rule(id="r2", runs=5)])).insert()
    yield name
    client: AsyncMongoClient[dict[str, object]] = AsyncMongoClient(URI)
    await client.drop_database(name)
    await client.close()
    await disconnect()


async def test_matched_updates_the_item_the_filter_found(database: str) -> None:
    assert await Warn.update_one(Warn.reasons.any(Reason.mod == 8), Warn.reasons.matched(Reason.text).set("changed"))
    warn = await Warn.find_one(Warn.user == 1)
    assert warn is not None and [r.text for r in warn.reasons] == ["a", "changed"]
    # Values are checked against the item's field.
    with pytest.raises(ValidationError):
        await Warn.update_one(Warn.reasons.any(Reason.mod == 8), Warn.reasons.matched(Reason.text).set(""))


async def test_matched_works_inside_embedded_documents(database: str) -> None:
    rules = Guild.settings.at(Settings.rules)
    found = Guild.gid == 1
    assert await Guild.update_one(found & (rules.each(Rule.id) == "r2"), rules.matched(Rule.runs).inc(1))
    assert not await Guild.update_one(found & (rules.each(Rule.id) == "r9"), rules.matched(Rule.runs).inc(1))
    guild = await Guild.find_one(found)
    assert guild is not None and [r.runs for r in guild.settings.rules] == [0, 6]


async def test_first_match_loads_only_the_matching_item(database: str) -> None:
    rules = Guild.settings.at(Settings.rules)
    query = Guild.find(Guild.gid == 1, rules.each(Rule.id) == "r2").select(rules.first_match())
    raw = await query.raw()
    assert raw == [{"settings": {"rules": [{"id": "r2", "runs": 5}]}}]
    warn = await Warn.find(Warn.reasons.each(Reason.mod) == 7).select(Warn.reasons.first_match()).first()
    assert warn is not None and [r.text for r in warn.reasons] == ["a"]


async def test_nested_select_loads_only_that_part(database: str) -> None:
    rules = Guild.settings.at(Settings.rules)
    raw = await Guild.find(Guild.gid == 1).select(rules).raw()
    assert raw == [{"settings": {"rules": [{"id": "r1", "runs": 0}, {"id": "r2", "runs": 5}]}}]
    guild = await Guild.find(Guild.gid == 1).select(rules).first()
    assert guild is not None and [r.id for r in guild.settings.rules] == ["r1", "r2"]
    with pytest.raises(MissingFieldError):
        _ = guild.settings.name


async def test_save_refuses_fields_loaded_in_part(database: str) -> None:
    warn = (
        await Warn.find(Warn.reasons.each(Reason.mod) == 7)
        .select(Warn.reasons.first_match(), Warn.warns, Warn.saved)
        .first()
    )
    assert warn is not None
    warn.warns = 3
    await warn.save()  # `reasons` wasn't touched: fine
    assert len(warn.reasons) == 1
    warn.warns = 4
    with pytest.raises(ValueError, match="loaded in part"):
        await warn.save()
    stored = await Warn.find_one(Warn.user == 1)
    assert stored is not None and (stored.warns, len(stored.reasons)) == (3, 2)
