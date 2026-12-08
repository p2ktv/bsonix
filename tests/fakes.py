from __future__ import annotations

import copy
import itertools
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any, cast

from bson import ObjectId
from bson.codec_options import CodecOptions
from pymongo.errors import DuplicateKeyError


def _compare(op: str, a: Any, b: Any) -> bool:
    if op in ("$gt", "$gte", "$lt", "$lte") and a is None:
        return False
    checks: dict[str, Callable[[], bool]] = {
        "$gt": lambda: a > b,
        "$gte": lambda: a >= b,
        "$lt": lambda: a < b,
        "$lte": lambda: a <= b,
        "$ne": lambda: a != b,
        "$eq": lambda: a == b,
        "$in": lambda: a in b,
        "$nin": lambda: a not in b,
    }
    return checks[op]()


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


def apply_update(doc: dict[str, Any], update: dict[str, Any], *, inserted: bool) -> bool:
    """Apply an update document in place; returns whether it changed anything."""
    before = copy.deepcopy(doc)
    for op, fields in update.items():
        for key, value in cast("dict[str, Any]", fields).items():
            current: Any = doc.get(key)
            if op == "$set" or (op == "$setOnInsert" and inserted):
                doc[key] = value
            elif op == "$unset":
                doc.pop(key, None)
            elif op == "$inc":
                doc[key] = (current or 0) + value
            elif op == "$min":
                doc[key] = value if current is None or value < current else current
            elif op == "$max":
                doc[key] = value if current is None or value > current else current
            elif op == "$push":
                doc[key] = [*(current or []), *value["$each"]]
            elif op == "$addToSet":
                items: list[Any] = list(current or [])
                items.extend(item for item in cast("list[Any]", value["$each"]) if item not in items)
                doc[key] = items
            elif op == "$pull":
                doc[key] = [item for item in cast("list[Any]", current or []) if item not in value["$in"]]
            elif op != "$setOnInsert":
                raise NotImplementedError(op)
    return doc != before


@dataclass
class Result:
    inserted_id: Any = None
    deleted_count: int = 0
    matched_count: int = 0
    modified_count: int = 0
    upserted_id: Any = None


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


class FakeStream:
    def __init__(self, events: list[dict[str, Any]]) -> None:
        self._events = events
        self.closed = False

    def __aiter__(self) -> AsyncIterator[dict[str, Any]]:
        async def gen() -> AsyncIterator[dict[str, Any]]:
            for event in self._events:
                yield event

        return gen()

    async def close(self) -> None:
        self.closed = True


@dataclass
class FakeCollection:
    name: str
    docs: list[dict[str, Any]] = field(default_factory=list)
    calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = field(default_factory=list)
    unique: list[str] = field(default_factory=list)
    sessions: list[tuple[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    projections: list[dict[str, int]] = field(default_factory=list)
    indexes: dict[str, dict[str, Any]] = field(default_factory=dict)
    codec_options: CodecOptions[Any] = field(default_factory=lambda: CodecOptions())
    watched: list[tuple[list[dict[str, Any]], dict[str, Any]]] = field(default_factory=list)

    def _record(self, method: str, *args: Any, **kwargs: Any) -> None:
        # The session is checked by its own tests; leaving it out keeps the other call assertions short.
        session = kwargs.pop("session", None)
        if session is not None:
            self.sessions.append((method, session))
        self.calls.append((method, args, kwargs))

    def _check_unique(self, doc: dict[str, Any]) -> None:
        for key in self.unique:
            if any(other.get(key) == doc.get(key) and other is not doc for other in self.docs):
                raise DuplicateKeyError(f"E11000 duplicate key {key}")

    def find(
        self,
        query: dict[str, Any],
        *,
        projection: dict[str, int] | None = None,
        sort: list[tuple[str, int]] | None = None,
        skip: int = 0,
        limit: int = 0,
        session: Any = None,
    ) -> FakeCursor:
        self._record("find", query, sort=sort, skip=skip, limit=limit, session=session)
        if projection is not None:
            self.projections.append(projection)
        found = [doc for doc in self.docs if matches(doc, query)]
        for key, direction in reversed(sort or []):
            found.sort(key=lambda doc: cast("Any", doc.get(key)), reverse=direction == -1)
        found = found[skip:]
        found = found[:limit] if limit else found
        if projection is not None:
            found = [{key: value for key, value in doc.items() if key in projection} for doc in found]
        return FakeCursor(found)

    async def find_one(self, query: dict[str, Any], *, session: Any = None) -> dict[str, Any] | None:
        self._record("find_one", query, session=session)
        return next((doc for doc in self.docs if matches(doc, query)), None)

    async def count_documents(self, query: dict[str, Any], session: Any = None, **options: int) -> int:
        self._record("count_documents", query, **options, session=session)
        return sum(1 for doc in self.docs if matches(doc, query))

    async def insert_one(self, doc: dict[str, Any], *, session: Any = None) -> Result:
        self._record("insert_one", doc, session=session)
        self._check_unique(doc)
        doc.setdefault("_id", ObjectId())
        self.docs.append(doc)
        return Result(inserted_id=doc["_id"])

    async def insert_many(self, docs: list[dict[str, Any]], *, ordered: bool, session: Any = None) -> Result:
        self._record("insert_many", docs, ordered=ordered, session=session)
        for doc in docs:
            self._check_unique(doc)
            doc.setdefault("_id", ObjectId())
            self.docs.append(doc)
        return Result()

    async def replace_one(
        self, query: dict[str, Any], doc: dict[str, Any], *, upsert: bool, session: Any = None
    ) -> Result:
        self._record("replace_one", query, doc, upsert=upsert, session=session)
        self.docs = [d for d in self.docs if not matches(d, query)]
        self.docs.append(doc)
        return Result()

    def _upsert(self, query: dict[str, Any], update: dict[str, Any]) -> dict[str, Any]:
        doc: dict[str, Any] = {key: value for key, value in query.items() if not key.startswith("$")}
        for part in query.get("$and", []):
            doc.update({key: value for key, value in part.items() if not key.startswith("$")})
        apply_update(doc, update, inserted=True)
        self._check_unique(doc)
        doc.setdefault("_id", ObjectId())
        self.docs.append(doc)
        return doc

    async def update_one(
        self,
        query: dict[str, Any],
        update: dict[str, Any],
        *,
        upsert: bool = False,
        array_filters: Any = None,
        session: Any = None,
    ) -> Result:
        self._record("update_one", query, update, upsert=upsert, session=session)
        for doc in self.docs:
            if matches(doc, query):
                return Result(matched_count=1, modified_count=int(apply_update(doc, update, inserted=False)))
        if upsert:
            return Result(upserted_id=self._upsert(query, update)["_id"])
        return Result()

    async def update_many(
        self, query: dict[str, Any], update: dict[str, Any], *, array_filters: Any = None, session: Any = None
    ) -> Result:
        self._record("update_many", query, update, session=session)
        found = [doc for doc in self.docs if matches(doc, query)]
        modified = sum(apply_update(doc, update, inserted=False) for doc in found)
        return Result(matched_count=len(found), modified_count=modified)

    async def find_one_and_update(
        self, query: dict[str, Any], update: dict[str, Any], *, upsert: bool, return_document: Any, session: Any = None
    ) -> dict[str, Any] | None:
        self._record("find_one_and_update", query, update, upsert=upsert, session=session)
        for doc in self.docs:
            if matches(doc, query):
                apply_update(doc, update, inserted=False)
                return copy.deepcopy(doc)
        return copy.deepcopy(self._upsert(query, update)) if upsert else None

    async def delete_one(self, query: dict[str, Any], *, session: Any = None) -> Result:
        self._record("delete_one", query, session=session)
        for index, doc in enumerate(self.docs):
            if matches(doc, query):
                del self.docs[index]
                return Result(deleted_count=1)
        return Result()

    async def delete_many(self, query: dict[str, Any], *, session: Any = None) -> Result:
        self._record("delete_many", query, session=session)
        kept = [doc for doc in self.docs if not matches(doc, query)]
        deleted = len(self.docs) - len(kept)
        self.docs = kept
        return Result(deleted_count=deleted)

    async def watch(self, pipeline: list[dict[str, Any]], *, session: Any = None, **options: Any) -> FakeStream:
        self.watched.append((pipeline, options))
        return FakeStream(self.events)

    def with_options(self, **options: Any) -> FakeCollection:
        return self

    async def create_indexes(self, indexes: list[Any]) -> list[str]:
        self._record("create_indexes", indexes)
        for model in indexes:
            document = dict(model.document)
            self.indexes[document.pop("name")] = {**document, "key": list(document["key"].items())}
        return [model.document["name"] for model in indexes]

    async def index_information(self) -> dict[str, dict[str, Any]]:
        return {"_id_": {"key": [("_id", 1)]}, **self.indexes}

    async def drop_index(self, name: str) -> None:
        self._record("drop_index", name)
        del self.indexes[name]


class FakeDatabase:
    def __init__(self) -> None:
        self.collections: dict[str, FakeCollection] = {}
        self._ids = itertools.count()

    def __getitem__(self, name: str) -> FakeCollection:
        return self.collections.setdefault(name, FakeCollection(name))
