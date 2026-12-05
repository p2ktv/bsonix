from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, ClassVar, Self, cast

from pymongo import ReturnDocument
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.errors import DuplicateKeyError as PyMongoDuplicateKeyError

from .aggregate import Aggregation
from .bulk import Bulk
from .changes import ChangeStream, Operation, change_pipeline
from .client import collection_of
from .codec import encode
from .errors import DocumentNotFound, DuplicateKeyError
from .expr import Filter, Query, compile_filters
from .index import Index
from .loader import Loader
from .maintenance import IndexDiff, sync_indexes
from .model import Model, is_coroutine_function
from .query import FindQuery
from .session import current_session
from .update import Update, compile_updates


class Document(Model):
    """A model with its own collection: `class Warn(Document, collection="warns")`.

    Indexes go in an inner `class Meta: indexes = [...]`; `field(index=True)` adds a single-field one.
    """

    __slots__ = ()
    __bsonix_collection_name__: ClassVar[str]

    def __init_subclass__(cls, *, collection: str | None = None, **kwargs: Any) -> None:  # noqa: ANN401
        super().__init_subclass__(**kwargs)
        cls.__bsonix_collection_name__ = collection or _snake_case(cls.__name__)

    @classmethod
    def __bsonix_collection__(cls) -> AsyncCollection[dict[str, Any]]:
        return collection_of(cls)

    @property
    def pk(self) -> Any:  # noqa: ANN401
        """The stored `_id`, or None before the first insert."""
        return self._data.get("_id")

    @classmethod
    def find(cls, *filters: Filter[Self]) -> FindQuery[Self]:
        return FindQuery(cls, compile_filters(filters))

    @classmethod
    async def find_one(cls, *filters: Filter[Self]) -> Self | None:
        raw = await cls.__bsonix_collection__().find_one(compile_filters(filters), session=current_session())
        return None if raw is None else cls.from_raw(raw)

    @classmethod
    async def get(cls, pk: object) -> Self:
        """Return the document with this `_id`; raise `DocumentNotFound` if there is none.

        Calls in the same event loop tick share one query (`$in` over their ids); each gets its own document.
        Inside a transaction every call queries on its own, in the transaction.
        """
        if current_session() is None and pk.__hash__ is not None:
            loader: Loader | None = cls.__dict__.get("__bsonix_loader__")
            if loader is None:
                loader = Loader(cls)
                type.__setattr__(cls, "__bsonix_loader__", loader)
            raw = await loader.load(pk)
        else:
            raw = await cls.__bsonix_collection__().find_one({"_id": pk}, session=current_session())
        if raw is None:
            raise DocumentNotFound(f"No {cls.__name__} with _id {pk!r}")
        return cls.from_raw(raw)

    @classmethod
    def aggregate(cls) -> Aggregation[Self]:
        """Start a pipeline: `Warn.aggregate().match(...).group(Stats, by=Warn.user, total=Sum(Warn.warns))`."""
        return Aggregation(cls, cls, [])

    @classmethod
    async def count(cls, *filters: Filter[Self]) -> int:
        return await cls.__bsonix_collection__().count_documents(compile_filters(filters), session=current_session())

    @classmethod
    async def delete_many(cls, *filters: Filter[Self]) -> int:
        """Delete every matching document and return how many went. Without filters nothing is deleted."""
        if not filters:
            raise ValueError("delete_many() needs a filter; use Filter.raw({}) to delete everything")
        result = await cls.__bsonix_collection__().delete_many(compile_filters(filters), session=current_session())
        return result.deleted_count

    @classmethod
    async def insert_many(cls, documents: Iterable[Self]) -> list[Self]:
        docs = list(documents)
        for doc in docs:
            await doc._before_save()
        if docs:
            try:
                await cls.__bsonix_collection__().insert_many(
                    [doc._data for doc in docs], ordered=False, session=current_session()
                )
            except PyMongoDuplicateKeyError as exc:
                raise DuplicateKeyError(str(exc)) from exc
            for doc in docs:
                doc._mark_stored()
        return docs

    @classmethod
    async def update_one(cls, where: Filter[Self], *updates: Update[Self], upsert: bool = False) -> bool:
        """Apply the updates to the first match; returns whether one matched (or was inserted, with `upsert`).

        An upsert inserts the filter's equality fields, the updates and the defaults of every other field.
        """
        query, update = cls._update_parts(where, updates, upsert=upsert)
        try:
            result = await cls.__bsonix_collection__().update_one(
                query, update, upsert=upsert, session=current_session()
            )
        except PyMongoDuplicateKeyError as exc:
            raise DuplicateKeyError(str(exc)) from exc
        return result.matched_count == 1 or result.upserted_id is not None

    @classmethod
    async def update_many(cls, where: Filter[Self], *updates: Update[Self]) -> int:
        """Apply the updates to every match and return how many changed. Use `Filter.raw({})` to update all."""
        query, update = cls._update_parts(where, updates, upsert=False)
        try:
            result = await cls.__bsonix_collection__().update_many(query, update, session=current_session())
        except PyMongoDuplicateKeyError as exc:
            raise DuplicateKeyError(str(exc)) from exc
        return result.modified_count

    @classmethod
    async def find_one_and_update(
        cls, where: Filter[Self], *updates: Update[Self], upsert: bool = False
    ) -> Self | None:
        """Apply the updates to the first match atomically and return it as stored afterwards."""
        query, update = cls._update_parts(where, updates, upsert=upsert)
        try:
            raw = await cls.__bsonix_collection__().find_one_and_update(
                query, update, upsert=upsert, return_document=ReturnDocument.AFTER, session=current_session()
            )
        except PyMongoDuplicateKeyError as exc:
            raise DuplicateKeyError(str(exc)) from exc
        return None if raw is None else cls.from_raw(raw)

    @classmethod
    def _update_parts(
        cls, where: Filter[Self], updates: Iterable[Update[Self]], *, upsert: bool
    ) -> tuple[Query, Query]:
        update = compile_updates(cls, updates)
        if upsert:
            defaults = _insert_defaults(cls, where.query, update)
            if defaults:
                update["$setOnInsert"] = defaults
        return where.query, update

    @classmethod
    def bulk(cls, *, ordered: bool = True) -> Bulk[Self]:
        """Batch inserts, updates and deletes into one round trip; see `Bulk`."""
        return Bulk(cls, ordered=ordered)

    @classmethod
    def watch(
        cls,
        *filters: Filter[Self],
        operations: Sequence[Operation] | None = None,
        resume_after: Mapping[str, Any] | None = None,
    ) -> ChangeStream[Self]:
        """Stream changes to this collection: `async for change in Warn.watch(Warn.guild == 1): ...`.

        Filters match the document after the change, so deletes (which have none) only arrive without filters.
        Needs a replica set or sharded cluster.
        """
        options: dict[str, Any] = {"full_document": "updateLookup"}
        if resume_after is not None:
            options["resume_after"] = resume_after
        return ChangeStream(cls, change_pipeline(compile_filters(filters), operations), options)

    @classmethod
    async def sync_indexes(cls, *, drop_extra: bool = False, recreate: bool = True, dry_run: bool = False) -> IndexDiff:
        """Create missing indexes, recreate changed ones unless `recreate=False` (and drop undeclared ones with
        `drop_extra`)."""
        return await sync_indexes(cls, drop_extra=drop_extra, recreate=recreate, dry_run=dry_run)

    @classmethod
    def declared_indexes(cls) -> list[Index]:
        meta = getattr(cls, "Meta", None)
        declared = list(getattr(meta, "indexes", []))
        for f in cls.__bsonix_fields__.values():
            if f.info.index or f.info.unique:
                declared.append(Index(f.key, unique=f.info.unique))
        return declared

    async def insert(self) -> Self:
        """Validate and insert; the generated `_id` is stored on the document."""
        await self._before_save()
        try:
            result = await self.__bsonix_collection__().insert_one(self._data, session=current_session())
        except PyMongoDuplicateKeyError as exc:
            raise DuplicateKeyError(str(exc)) from exc
        self._data["_id"] = result.inserted_id
        self._mark_stored()
        return self

    async def save(self) -> Self:
        """Validate and write the changes.

        A new document is inserted (or upserted by `_id` when it has one). A loaded one writes only the fields that
        were assigned or read as lists or embedded documents (which can change in place) with `$set`, so concurrent
        updates to other fields survive. Nothing changed, nothing is written.
        """
        if self._whole and self.pk is None:
            return await self.insert()
        await self._before_save()
        changed = self._changed
        collection = self.__bsonix_collection__()
        try:
            if self._whole:
                await collection.replace_one({"_id": self.pk}, self._data, upsert=True, session=current_session())
            elif changed:
                data = self._data
                # A changed key that is gone was set to None on an `omit_none` field: remove it.
                update: Query = {}
                if fields := {key: data[key] for key in changed if key in data}:
                    update["$set"] = fields
                if gone := [key for key in changed if key not in data]:
                    update["$unset"] = dict.fromkeys(gone, "")
                result = await collection.update_one({"_id": self.pk}, update, session=current_session())
                if result.matched_count == 0:
                    raise DocumentNotFound(f"{type(self).__name__} {self.pk!r} was deleted before save()")
        except PyMongoDuplicateKeyError as exc:
            raise DuplicateKeyError(str(exc)) from exc
        self._mark_stored()
        return self

    async def update(self, *updates: Update[Self]) -> Self:
        """Apply the updates to this document atomically on the server and load the result.

        Like `reload()`, this replaces local changes that weren't saved.
        """
        if self.pk is None:
            raise DocumentNotFound(f"{type(self).__name__} isn't stored yet: insert() it first")
        fresh = await type(self).find_one_and_update(Filter({"_id": self.pk}), *updates)
        if fresh is None:
            raise DocumentNotFound(f"No {type(self).__name__} with _id {self.pk!r}")
        self._load(fresh._data)
        return self

    async def delete(self) -> bool:
        """Delete this document by `_id`; returns whether it existed."""
        if self.pk is None:
            return False
        result = await self.__bsonix_collection__().delete_one({"_id": self.pk}, session=current_session())
        return result.deleted_count == 1

    async def reload(self) -> Self:
        """Replace the local values with the stored ones."""
        fresh = await type(self).get(self.pk)
        self._load(fresh._data)
        return self

    async def _before_save(self) -> None:
        type(self).__bsonix_resolve__()
        for hook in type(self).__bsonix_hooks__.get("before_save", []):
            if is_coroutine_function(hook):
                await hook(self)
            else:
                hook(self)
        # The constructor checked the rest; reads are trusted until something changes.
        if self._changed:
            self.validate(only=self._changed)


def _insert_defaults(model: type[Document], query: Query, update: Query) -> dict[str, object]:
    # What an upsert must add so the inserted document is complete. Keys the filter pins or the update changes
    # are left out: MongoDB rejects two writes to one path.
    taken = _equality_keys(query) | {key for fields in update.values() for key in fields}
    return {
        f.key: encode(f.info.make_default())
        for f in model.__bsonix_fields__.values()
        if f.info.has_default and not f.info.omit_none and f.key not in taken
    }


def _equality_keys(query: Query) -> set[str]:
    keys: set[str] = set()
    for key, value in query.items():
        if key == "$and":
            for part in cast("list[Query]", value):
                keys |= _equality_keys(part)
        elif not key.startswith("$"):
            keys.add(key)
    return keys


def _snake_case(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()
