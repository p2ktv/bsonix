from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Self

from pymongo import DeleteMany, DeleteOne, InsertOne, UpdateMany, UpdateOne
from pymongo.errors import BulkWriteError

from .errors import DuplicateKeyError
from .quiet import guarded
from .session import current_session

if TYPE_CHECKING:
    from types import TracebackType

    from .document import Document
    from .expr import Filter
    from .update import Update

type _Request = InsertOne[dict[str, Any]] | UpdateOne | UpdateMany | DeleteOne | DeleteMany


@dataclass(frozen=True, slots=True)
class BulkResult:
    inserted: int
    matched: int
    modified: int
    deleted: int
    upserted: int
    # Positions (in the order the writes were added) of the upserts that inserted a document.
    upserted_at: frozenset[int] = field(default=frozenset())


def _no_result(_: object) -> BulkResult:
    return BulkResult(0, 0, 0, 0, 0)


class Bulk[D: "Document"]:
    """Collects writes and sends them in one round trip: `async with Warn.bulk() as bulk: bulk.insert(w)`.

    The block sends them when it ends without an error; `execute()` sends them by hand. With `ordered` (the
    default) MongoDB stops at the first failing write.
    """

    __slots__ = ("_inserts", "_model", "_ordered", "_requests")

    def __init__(self, model: type[D], *, ordered: bool = True) -> None:
        self._model = model
        self._ordered = ordered
        self._requests: list[_Request] = []
        self._inserts: list[D] = []

    def __len__(self) -> int:
        return len(self._requests)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        if exc_type is None:
            await self.execute()

    def insert(self, document: D) -> Self:
        self._requests.append(InsertOne(document._data))
        self._inserts.append(document)
        return self

    def update_one(self, where: Filter[D], *updates: Update[D], upsert: bool = False) -> Self:
        query, update = self._model._update_parts(where, updates, upsert=upsert)
        self._requests.append(UpdateOne(query, update, upsert=upsert))
        return self

    def update_many(self, where: Filter[D], *updates: Update[D]) -> Self:
        query, update = self._model._update_parts(where, updates, upsert=False)
        self._requests.append(UpdateMany(query, update))
        return self

    def delete_one(self, where: Filter[D]) -> Self:
        self._requests.append(DeleteOne(self._model._where((where,))))
        return self

    def delete_many(self, where: Filter[D]) -> Self:
        self._requests.append(DeleteMany(self._model._where((where,))))
        return self

    @guarded(_no_result)
    async def execute(self) -> BulkResult:
        """Validate the inserts, send every write and clear the batch."""
        if not self._requests:
            return BulkResult(0, 0, 0, 0, 0)
        for document in self._inserts:
            await document._before_save()
        requests, inserts = self._requests, self._inserts
        self._requests, self._inserts = [], []
        collection = self._model.__bsonix_collection__()
        try:
            result = await collection.bulk_write(requests, ordered=self._ordered, session=current_session())
        except BulkWriteError as exc:
            if any(error.get("code") == 11000 for error in exc.details.get("writeErrors", [])):
                raise DuplicateKeyError(str(exc)) from exc
            raise
        for document in inserts:
            document._mark_stored()
        return BulkResult(
            inserted=result.inserted_count,
            matched=result.matched_count,
            modified=result.modified_count,
            deleted=result.deleted_count,
            upserted=result.upserted_count,
            upserted_at=frozenset(result.upserted_ids or ()),
        )
