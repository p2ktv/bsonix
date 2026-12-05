from __future__ import annotations

import itertools
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, cast

from bson import ObjectId
from pymongo.errors import DuplicateKeyError


def _compare(op: str, a: Any, b: Any) -> bool:
    if op in ("$gt", "$gte", "$lt", "$lte") and a is None:
        return False
    return {
        "$gt": lambda: a > b,
        "$gte": lambda: a >= b,
        "$lt": lambda: a < b,
        "$lte": lambda: a <= b,
        "$ne": lambda: a != b,
        "$eq": lambda: a == b,
        "$in": lambda: a in b,
        "$nin": lambda: a not in b,
    }[op]()


def matches(doc: dict[str, Any], query: dict[str, Any]) -> bool:
    """A small subset of MongoDB's query language, enough for the unit tests."""
    for key, cond in query.items():
        if key == "$and":
            if not all(matches(doc, part) for part in cond):
                return False
        elif key == "$or":
            if not any(matches(doc, part) for part in cond):
                return False
        elif key == "$nor":
            if any(matches(doc, part) for part in cond):
                return False
        elif isinstance(cond, dict) and cond and all(str(op).startswith("$") for op in cast("dict[str, Any]", cond)):
            value = doc.get(key)
            for op, operand in cast("dict[str, Any]", cond).items():
                if op == "$exists":
                    if (key in doc) != operand:
                        return False
                elif not _compare(op, value, operand):
                    return False
        elif doc.get(key) != cond:
            return False
    return True


@dataclass
class Result:
    inserted_id: Any = None
    deleted_count: int = 0


class FakeCursor:
    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = docs

    async def to_list(self) -> list[dict[str, Any]]:
        return list(self._docs)

    def __aiter__(self) -> AsyncIterator[dict[str, Any]]:
        async def gen() -> AsyncIterator[dict[str, Any]]:
            for doc in self._docs:
                yield doc

        return gen()


@dataclass
class FakeCollection:
    name: str
    docs: list[dict[str, Any]] = field(default_factory=list)
    calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = field(default_factory=list)
    unique: list[str] = field(default_factory=list)

    def _record(self, method: str, *args: Any, **kwargs: Any) -> None:
        self.calls.append((method, args, kwargs))

    def _check_unique(self, doc: dict[str, Any]) -> None:
        for key in self.unique:
            if any(other.get(key) == doc.get(key) and other is not doc for other in self.docs):
                raise DuplicateKeyError(f"E11000 duplicate key {key}")

    def find(self, query: dict[str, Any], *, sort: list[tuple[str, int]] | None, skip: int, limit: int) -> FakeCursor:
        self._record("find", query, sort=sort, skip=skip, limit=limit)
        found = [doc for doc in self.docs if matches(doc, query)]
        for key, direction in reversed(sort or []):
            found.sort(key=lambda doc: cast("Any", doc.get(key)), reverse=direction == -1)
        found = found[skip:]
        return FakeCursor(found[:limit] if limit else found)

    async def find_one(self, query: dict[str, Any]) -> dict[str, Any] | None:
        self._record("find_one", query)
        return next((doc for doc in self.docs if matches(doc, query)), None)

    async def count_documents(self, query: dict[str, Any], **options: int) -> int:
        self._record("count_documents", query, **options)
        return sum(1 for doc in self.docs if matches(doc, query))

    async def insert_one(self, doc: dict[str, Any]) -> Result:
        self._record("insert_one", doc)
        self._check_unique(doc)
        doc.setdefault("_id", ObjectId())
        self.docs.append(doc)
        return Result(inserted_id=doc["_id"])

    async def insert_many(self, docs: list[dict[str, Any]], *, ordered: bool) -> Result:
        self._record("insert_many", docs, ordered=ordered)
        for doc in docs:
            self._check_unique(doc)
            doc.setdefault("_id", ObjectId())
            self.docs.append(doc)
        return Result()

    async def replace_one(self, query: dict[str, Any], doc: dict[str, Any], *, upsert: bool) -> Result:
        self._record("replace_one", query, doc, upsert=upsert)
        self.docs = [d for d in self.docs if not matches(d, query)]
        self.docs.append(doc)
        return Result()

    async def delete_one(self, query: dict[str, Any]) -> Result:
        self._record("delete_one", query)
        for index, doc in enumerate(self.docs):
            if matches(doc, query):
                del self.docs[index]
                return Result(deleted_count=1)
        return Result()

    async def delete_many(self, query: dict[str, Any]) -> Result:
        self._record("delete_many", query)
        kept = [doc for doc in self.docs if not matches(doc, query)]
        deleted = len(self.docs) - len(kept)
        self.docs = kept
        return Result(deleted_count=deleted)

    async def create_indexes(self, indexes: list[Any]) -> list[str]:
        self._record("create_indexes", indexes)
        return [model.document["name"] for model in indexes]


class FakeDatabase:
    def __init__(self) -> None:
        self.collections: dict[str, FakeCollection] = {}
        self._ids = itertools.count()

    def __getitem__(self, name: str) -> FakeCollection:
        return self.collections.setdefault(name, FakeCollection(name))
