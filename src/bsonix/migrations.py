from __future__ import annotations

import asyncio
import datetime
import os
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from pymongo.asynchronous.collection import AsyncCollection
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError as PyMongoDuplicateKeyError

from .errors import MigrationLockedError

type Database = AsyncDatabase[dict[str, Any]]
type Step = Callable[[Database], Awaitable[None]]

_LOCK_ID = "lock"


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    name: str
    run: Step


class Migrations:
    """Numbered steps that change stored data, each applied once per database, in order.

        migrations = Migrations()

        @migrations.step(1, "Store warn reasons as a list")
        async def _(db: AsyncDatabase[dict[str, Any]]) -> None:
            await db.warns.update_many({"reason": {"$type": "string"}}, [{"$set": {"reasons": ["$reason"]}}])

        await migrations.apply(db)

    `apply()` takes a lock in the database, so processes starting together run each step once. A step is
    recorded after it finishes: one that crashes halfway runs again next time, so write steps that can.
    """

    def __init__(self, collection: str = "bsonix_migrations") -> None:
        self.collection = collection
        self._steps: dict[int, Migration] = {}

    @property
    def steps(self) -> list[Migration]:
        return [self._steps[version] for version in sorted(self._steps)]

    def step(self, version: int, name: str) -> Callable[[Step], Step]:
        if version < 1:
            raise ValueError("migration versions start at 1")
        if version in self._steps:
            raise ValueError(f"migration {version} is defined twice")

        def register(run: Step) -> Step:
            self._steps[version] = Migration(version, name, run)
            return run

        return register

    async def applied(self, db: Database) -> set[int]:
        records = await db[self.collection].find({}).to_list()
        return {record["_id"] for record in records if isinstance(record["_id"], int)}

    async def pending(self, db: Database) -> list[Migration]:
        done = await self.applied(db)
        return [migration for migration in self.steps if migration.version not in done]

    async def apply(
        self, db: Database, *, wait: float = 60.0, lock_ttl: datetime.timedelta = datetime.timedelta(minutes=10)
    ) -> list[Migration]:
        """Run the pending steps and return them. Waits up to `wait` seconds for another process's run.

        A lock older than `lock_ttl` counts as left behind by a crashed process and is taken over.
        """
        collection = db[self.collection]
        owner = f"{socket.gethostname()}:{os.getpid()}:{id(self)}"
        deadline = asyncio.get_running_loop().time() + wait
        while not await _acquire(collection, owner, lock_ttl):
            if asyncio.get_running_loop().time() >= deadline:
                raise MigrationLockedError(f"{self.collection} is locked by another process")
            await asyncio.sleep(0.5)
        try:
            ran: list[Migration] = []
            # Read after locking: the process that held the lock may have applied them already.
            for migration in await self.pending(db):
                await migration.run(db)
                await collection.insert_one({"_id": migration.version, "name": migration.name, "applied_at": _now()})
                ran.append(migration)
                await _acquire(collection, owner, lock_ttl)
            return ran
        finally:
            await collection.delete_one({"_id": _LOCK_ID, "owner": owner})


async def _acquire(collection: AsyncCollection[dict[str, Any]], owner: str, ttl: datetime.timedelta) -> bool:
    now = _now()
    # Matches a free, expired or own lock; a lock someone else holds makes the upsert collide on `_id`.
    query = {"_id": _LOCK_ID, "$or": [{"until": {"$lt": now}}, {"owner": owner}]}
    try:
        await collection.update_one(query, {"$set": {"owner": owner, "until": now + ttl}}, upsert=True)
    except PyMongoDuplicateKeyError:
        return False
    return True


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)
