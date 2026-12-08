from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any, ClassVar, Self, cast

from pymongo import ReturnDocument
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.errors import DuplicateKeyError as PyMongoDuplicateKeyError

from .codec import encode
from .errors import DuplicateKeyError
from .expr import Expr, Filter, Query, compile_filters
from .model import Model
from .quiet import ErrorMode, false, guarded, no_items, nothing, zero
from .session import current_session
from .update import Update, compile_updates


class CollectionOps(Model):
    """The operations of `Document` that act on the collection rather than on one loaded document."""

    __slots__ = ()
    # Upserts add the defaults of the fields they don't set (`$setOnInsert`); `upsert_defaults=False` on the class
    # turns that off, for collections whose other writers rely on missing keys.
    __bsonix_upsert_defaults__: ClassVar[bool] = True
    # `errors="quiet"` on the class: database errors (connection, timeout, server) become the empty result of the
    # call, logged and passed to `on_error` listeners. Duplicate keys, validation and transactions still raise.
    __bsonix_errors__: ClassVar[ErrorMode] = "raise"

    @classmethod
    def __bsonix_collection__(cls) -> AsyncCollection[dict[str, Any]]:
        raise NotImplementedError

    @classmethod
    def _where(cls, filters: Iterable[Filter[Any]]) -> Query:
        """The filters as one query; a variant of a polymorphic collection only ever sees its own documents."""
        query = compile_filters(filters)
        tag = cls.__bsonix_tag__
        if tag is None:
            return query
        scope: Query = {cast("str", cls.__bsonix_tag_field__): tag}
        return {"$and": [query, scope]} if query else scope

    @classmethod
    @guarded(false)
    async def delete_one(cls, *filters: Filter[Self]) -> bool:
        """Delete the first matching document; returns whether there was one."""
        if not filters:
            raise ValueError("delete_one() needs a filter")
        result = await cls.__bsonix_collection__().delete_one(cls._where(filters), session=current_session())
        return result.deleted_count == 1

    @classmethod
    @guarded(nothing)
    async def find_one_and_delete(cls, *filters: Filter[Self]) -> Self | None:
        """Delete the first matching document and return it."""
        if not filters:
            raise ValueError("find_one_and_delete() needs a filter")
        raw = await cls.__bsonix_collection__().find_one_and_delete(cls._where(filters), session=current_session())
        return None if raw is None else cls.from_raw(raw)

    @classmethod
    @guarded(no_items)
    async def distinct[T](cls, field: Expr[T, Self], *filters: Filter[Self]) -> list[T]:
        """The distinct stored values of `field` among the matching documents (list fields give their items)."""
        values = await cls.__bsonix_collection__().distinct(field.key, cls._where(filters), session=current_session())
        return cast("list[T]", values)

    @classmethod
    @guarded(false)
    async def replace_one(cls, where: Filter[Self], document: Self, *, upsert: bool = False) -> bool:
        """Validate `document` and store it in place of the first match (inserted with `upsert`); returns whether
        one matched or was inserted. The stored `_id` stays: `document`'s own is not sent."""
        document.validate()
        body = {key: value for key, value in document.to_raw().items() if key != "_id"}
        try:
            result = await cls.__bsonix_collection__().replace_one(
                cls._where((where,)), body, upsert=upsert, session=current_session()
            )
        except PyMongoDuplicateKeyError as exc:
            raise DuplicateKeyError(str(exc)) from exc
        document._mark_stored()
        return result.matched_count == 1 or result.upserted_id is not None

    @classmethod
    @guarded(zero)
    async def delete_many(cls, *filters: Filter[Self]) -> int:
        """Delete every matching document and return how many went. Without filters nothing is deleted."""
        if not filters:
            raise ValueError("delete_many() needs a filter; use Filter.raw({}) to delete everything")
        result = await cls.__bsonix_collection__().delete_many(cls._where(filters), session=current_session())
        return result.deleted_count

    @classmethod
    @guarded(false)
    async def update_one(
        cls,
        where: Filter[Self],
        *updates: Update[Self],
        upsert: bool = False,
        array_filters: Sequence[Mapping[str, Any]] | None = None,
    ) -> bool:
        """Apply the updates to the first match; returns whether one matched (or was inserted, with `upsert`).

        An upsert inserts the filter's equality fields, the updates and the defaults of every other field.
        `array_filters` go with `Update.raw` paths that name filtered positions (`{"$set": {"hubs.$[h].on": False}}`
        with `[{"h.id": {"$in": ids}}]`), MongoDB's `arrayFilters`, sent unchecked.
        """
        query, update = cls._update_parts(where, updates, upsert=upsert)
        filters = list(array_filters) if array_filters is not None else None
        try:
            result = await cls.__bsonix_collection__().update_one(
                query, update, upsert=upsert, array_filters=filters, session=current_session()
            )
        except PyMongoDuplicateKeyError as exc:
            raise DuplicateKeyError(str(exc)) from exc
        return result.matched_count == 1 or result.upserted_id is not None

    @classmethod
    @guarded(zero)
    async def update_many(
        cls, where: Filter[Self], *updates: Update[Self], array_filters: Sequence[Mapping[str, Any]] | None = None
    ) -> int:
        """Apply the updates to every match and return how many changed. Use `Filter.raw({})` to update all.
        `array_filters`: see `update_one`."""
        query, update = cls._update_parts(where, updates, upsert=False)
        filters = list(array_filters) if array_filters is not None else None
        try:
            result = await cls.__bsonix_collection__().update_many(
                query, update, array_filters=filters, session=current_session()
            )
        except PyMongoDuplicateKeyError as exc:
            raise DuplicateKeyError(str(exc)) from exc
        return result.modified_count

    @classmethod
    @guarded(nothing)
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
    ) -> tuple[Query, Query | list[Query]]:
        updates = list(updates)
        query = cls._where((where,))
        if any(update.op == "pipeline" for update in updates):
            if len(updates) != 1:
                raise ValueError("Update.pipeline() can't be combined with other updates")
            return query, cast("list[Query]", updates[0].value)
        update = compile_updates(cls, updates)
        if upsert and cls.__bsonix_upsert_defaults__:
            defaults = _insert_defaults(cls, query, update)
            if defaults:
                update.setdefault("$setOnInsert", {}).update(defaults)
        return query, update


def _insert_defaults(model: type[Model], query: Query, update: Query) -> dict[str, object]:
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
