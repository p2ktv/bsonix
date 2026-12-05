# The target of `bsonix migrate tests.cli_targets` in the CLI integration test.
from __future__ import annotations

from typing import Any

from pymongo.asynchronous.database import AsyncDatabase

from bsonix import Migrations

migrations = Migrations()


@migrations.step(1, "Seed a v0 note")
async def _(db: AsyncDatabase[dict[str, Any]]) -> None:
    await db.notes.insert_one({"body": "from v0"})
