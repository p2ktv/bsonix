# Reads and writes of a 50-field document: raw pymongo, bsonix and Beanie on the same data.
# BSONIX_TEST_URI="mongodb://127.0.0.1:27027/?replicaSet=rs0" uv run --group bench python -m benchmarks.wide
from __future__ import annotations

import asyncio
import os
import statistics
import sys
import time
from collections.abc import Awaitable, Callable
from typing import Any, cast
from uuid import uuid4

import beanie
import pydantic
from pymongo import AsyncMongoClient

from bsonix import Document, Field, connect, disconnect

DOCS = int(os.environ.get("BENCH_DOCS", "5000"))
ROUNDS = int(os.environ.get("BENCH_ROUNDS", "25"))

# 50 fields: 20 ints, 15 strings, 10 floats, 5 string lists.
FIELDS: dict[str, type] = {
    **{f"i{n}": int for n in range(20)},
    **{f"s{n}": str for n in range(15)},
    **{f"f{n}": float for n in range(10)},
    **{f"l{n}": list[str] for n in range(5)},
}


def sample(n: int) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for name, kind in FIELDS.items():
        if kind is int:
            values[name] = n
        elif kind is str:
            values[name] = f"value {n} of {name}"
        elif kind is float:
            values[name] = n / 3
        else:
            values[name] = ["a", "b", str(n)]
    return values


annotations = {name: Field[kind] for name, kind in FIELDS.items()}  # pyright: ignore[reportInvalidTypeArguments]
Wide = cast(
    "type[Document]",
    type(Document)("Wide", (Document,), {"__annotations__": annotations, "__module__": __name__}, collection="wide"),
)
WideBeanie = cast(
    "type[beanie.Document]",
    pydantic.create_model(  # pyright: ignore[reportCallIssue, reportUnknownMemberType]
        "WideBeanie",
        __base__=beanie.Document,
        **{name: (kind, ...) for name, kind in FIELDS.items()},  # pyright: ignore[reportArgumentType]
    ),
)


async def compare(variants: dict[str, Callable[[], Awaitable[object]]]) -> dict[str, list[float]]:
    """Seconds per variant and round; the variants alternate within each round, so drift hits all of them alike."""
    times: dict[str, list[float]] = {label: [] for label in variants}
    for _ in range(ROUNDS):
        for label, run in variants.items():
            start = time.perf_counter()
            await run()
            times[label].append(time.perf_counter() - start)
    return times


def paired_ratio(times: dict[str, list[float]], label: str, base: str) -> float:
    """How much slower `label` is than `base`: the median of the per-round differences over the median of `base`.
    Pairing rounds cancels the server's own drift, which is larger than the difference being measured."""
    differences = [a - b for a, b in zip(times[label], times[base], strict=True)]
    return statistics.median(differences) / statistics.median(times[base])


async def main() -> tuple[float, float]:
    uri = os.environ["BSONIX_TEST_URI"]
    name = f"bsonix_bench_{uuid4().hex[:8]}"
    client: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(uri)
    db = client[name]
    await connect(client, database=name, models=[Wide])
    await beanie.init_beanie(database=db, document_models=[WideBeanie])  # pyright: ignore[reportArgumentType, reportUnknownMemberType]
    # Beanie keeps its own collection (named after the class); both get the same documents.
    await db.wide.insert_many([sample(n) for n in range(DOCS)])
    await db.WideBeanie.insert_many([sample(n) for n in range(DOCS)])
    collection = db.wide

    async def raw_read() -> None:
        docs = await collection.find({}).to_list()
        for doc in docs:
            _ = doc["i0"], doc["s0"], doc["l0"]

    async def bsonix_read() -> None:
        docs = await Wide.find().to_list()
        for doc in docs:
            _ = doc.i0, doc.s0, doc.l0  # pyright: ignore[reportAttributeAccessIssue]

    async def beanie_read() -> None:
        docs = await WideBeanie.find_all().to_list()
        for doc in docs:
            _ = doc.i0, doc.s0, doc.l0  # pyright: ignore[reportAttributeAccessIssue]

    async def bsonix_read_all() -> None:
        for doc in await Wide.find().to_list():
            for field in FIELDS:
                getattr(doc, field)

    write_docs = 1000

    async def raw_write() -> None:
        await collection.insert_many([sample(n) for n in range(write_docs)])

    async def bsonix_write() -> None:
        await Wide.insert_many([Wide(**sample(n)) for n in range(write_docs)])

    async def beanie_write() -> None:
        await WideBeanie.insert_many([WideBeanie(**sample(n)) for n in range(write_docs)])

    try:
        times = await compare(
            {
                "read pymongo": raw_read,
                "read bsonix": bsonix_read,
                "read bsonix (all 50 fields)": bsonix_read_all,
                "read Beanie": beanie_read,
            }
        )
        times |= await compare(
            {"write pymongo": raw_write, "write bsonix": bsonix_write, "write Beanie": beanie_write}
        )
    finally:
        await client.drop_database(name)
        await disconnect()
        await client.close()

    results = {label: statistics.median(values) for label, values in times.items()}
    overhead = paired_ratio(times, "read bsonix", "read pymongo")
    versus_beanie = paired_ratio(times, "read Beanie", "read bsonix") + 1
    print(f"{DOCS} documents, 50 fields, median of {ROUNDS} interleaved rounds (ratios paired per round)")
    for label, seconds in results.items():
        print(f"  {label:<30} {seconds * 1000:8.1f} ms")
    print(f"  bsonix read overhead vs pymongo: {overhead:+.1%}")
    print(f"  Beanie read / bsonix read:       {versus_beanie:.1f}x")
    print(f"  Beanie write / bsonix write:     {results['write Beanie'] / results['write bsonix']:.1f}x")
    return overhead, versus_beanie


def run() -> int:
    overhead, versus_beanie = asyncio.run(main())
    if "--check" not in sys.argv:
        return 0
    # The 0.4 acceptance criteria.
    failed = [
        *(["read overhead above 10%"] if overhead > 0.10 else []),
        *(["less than 3x faster than Beanie"] if versus_beanie < 3 else []),
    ]
    for reason in failed:
        print(f"FAIL: {reason}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(run())
