# 1000 concurrent get(pk) calls over 50 ids, as when many events need the same guild configs at once.
# BSONIX_TEST_URI="mongodb://127.0.0.1:27027/?replicaSet=rs0" uv run --group bench python -m benchmarks.gets
from __future__ import annotations

import asyncio
import os
import statistics
import time
from typing import Any
from uuid import uuid4

from pymongo import AsyncMongoClient

from benchmarks.wide import Wide, sample
from bsonix import connect, disconnect

CALLS, IDS, ROUNDS = 1000, 50, 15


async def main() -> None:
    uri = os.environ["BSONIX_TEST_URI"]
    name = f"bsonix_bench_{uuid4().hex[:8]}"
    client: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(uri)
    await connect(client, database=name, models=[Wide])
    collection = client[name].wide
    ids = (await collection.insert_many([sample(n) for n in range(IDS)])).inserted_ids
    wanted = [ids[n % IDS] for n in range(CALLS)]

    async def pymongo_each() -> None:
        await asyncio.gather(*(collection.find_one({"_id": pk}) for pk in wanted))

    async def bsonix_get() -> None:
        await asyncio.gather(*(Wide.get(pk) for pk in wanted))

    times: dict[str, list[float]] = {"pymongo find_one each": [], "bsonix get (coalesced)": []}
    try:
        for _ in range(ROUNDS):
            for label, run in (("pymongo find_one each", pymongo_each), ("bsonix get (coalesced)", bsonix_get)):
                start = time.perf_counter()
                await run()
                times[label].append(time.perf_counter() - start)
    finally:
        await client.drop_database(name)
        await disconnect()
        await client.close()
    print(f"{CALLS} concurrent gets over {IDS} ids, median of {ROUNDS}")
    for label, values in times.items():
        print(f"  {label:<26} {statistics.median(values) * 1000:8.1f} ms")


if __name__ == "__main__":
    asyncio.run(main())
