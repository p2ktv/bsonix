from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, ClassVar, Self, cast

from pymongo.asynchronous.collection import AsyncCollection
from pymongo.errors import BulkWriteError
from pymongo.errors import DuplicateKeyError as PyMongoDuplicateKeyError

from .aggregate import Aggregation
from .bulk import Bulk
from .changes import ChangeStream, Operation, change_pipeline
from .client import collection_of
from .containers import PARTIAL
from .descriptors import Guarded
from .errors import DocumentNotFound, DuplicateKeyError
from .expr import Filter, Query
from .index import Index
from .loader import Loader
from .maintenance import IndexDiff, sync_indexes
from .model import Model, is_coroutine_function
from .query import FindQuery
from .quiet import ErrorMode, false, guarded, itself, no_items, nothing, zero
from .session import current_session
from .update import Update
from .writes import CollectionOps


class Document(CollectionOps):
    """A model with its own collection: `class Warn(Document, collection="warns")`.

    Indexes go in an inner `class Meta: indexes = [...]`; `field(index=True)` adds a single-field one.

    Several models can share one collection: the base names the stored key that tells them apart
    (`class Record(Document, collection="records", tag_field="kind")`) and each variant its value
    (`class Note(Record, tag="note")`). Reads through the base return the matching variant (the base itself for an
    unknown tag); every operation of a variant only sees its own documents. Only the base needs to be registered.
    """

    __slots__ = ()
    __bsonix_collection_name__: ClassVar[str]
    # The base of a polymorphic collection (on it and its variants), and its variants by tag (on the base).
    __bsonix_root__: ClassVar[type[Document] | None] = None
    __bsonix_variants__: ClassVar[dict[str, type[Document]]]

    def __init_subclass__(
        cls,
        *,
        collection: str | None = None,
        tag_field: str | None = None,
        tag: str | None = None,
        upsert_defaults: bool | None = None,
        errors: ErrorMode | None = None,
        **kwargs: Any,  # noqa: ANN401
    ) -> None:
        super().__init_subclass__(**kwargs)
        root = cls.__bsonix_root__
        if tag_field is not None:
            if root is not None:
                raise TypeError(f"{cls.__name__}: {root.__name__} already has a tag_field")
            cls.__bsonix_root__, cls.__bsonix_tag_field__, cls.__bsonix_variants__ = cls, tag_field, {}
            _dispatch_reads(cls)
        if root is not None:
            # A variant (or a subclass of one) lives in its base's collection.
            if collection is not None and collection != root.__bsonix_collection_name__:
                raise TypeError(f"{cls.__name__} shares {root.__name__}'s collection; it can't name another")
            if tag is not None:
                if tag in root.__bsonix_variants__:
                    raise TypeError(f"{cls.__name__}: tag {tag!r} is taken by {root.__bsonix_variants__[tag].__name__}")
                cls.__bsonix_tag__ = tag
                root.__bsonix_variants__[tag] = cls
        else:
            if tag is not None:
                raise TypeError(f"{cls.__name__}: tag= needs a base class with tag_field=")
            cls.__bsonix_collection_name__ = collection or _snake_case(cls.__name__)
        if upsert_defaults is not None:
            cls.__bsonix_upsert_defaults__ = upsert_defaults
        if errors is not None:
            cls.__bsonix_errors__ = errors

    @classmethod
    def __bsonix_collection__(cls) -> AsyncCollection[dict[str, Any]]:
        root = cls.__bsonix_root__
        if root is not None and root is not cls:
            return collection_of(cls, fallback=root)
        return collection_of(cls)

    @property
    def pk(self) -> Any:  # noqa: ANN401
        """The stored `_id`, or None before the first insert."""
        return self._data.get("_id")

    @classmethod
    def find(cls, *filters: Filter[Self]) -> FindQuery[Self]:
        return FindQuery(cls, cls._where(filters))

    @classmethod
    @guarded(nothing)
    async def find_one(cls, *filters: Filter[Self]) -> Self | None:
        raw = await cls.__bsonix_collection__().find_one(cls._where(filters), session=current_session())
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
        tag = cls.__bsonix_tag__
        if raw is None or (tag is not None and raw.get(cast("str", cls.__bsonix_tag_field__)) != tag):
            raise DocumentNotFound(f"No {cls.__name__} with _id {pk!r}")
        return cls.from_raw(raw)

    @classmethod
    def aggregate(cls) -> Aggregation[Self]:
        """Start a pipeline: `Warn.aggregate().match(...).group(Stats, by=Warn.user, total=Sum(Warn.warns))`."""
        scope = cls._where(())
        return Aggregation(cls, cls, [{"$match": scope}] if scope else [])

    @classmethod
    @guarded(zero)
    async def count(cls, *filters: Filter[Self]) -> int:
        return await cls.__bsonix_collection__().count_documents(cls._where(filters), session=current_session())

    @classmethod
    @guarded(no_items)
    async def insert_many(cls, documents: Iterable[Self]) -> list[Self]:
        docs = list(documents)
        for doc in docs:
            await doc._before_save()
        if docs:
            try:
                await cls.__bsonix_collection__().insert_many(
                    [doc._data for doc in docs], ordered=False, session=current_session()
                )
            except BulkWriteError as exc:
                # Unordered: every document without an error was inserted, and is stored now.
                failed = {error.get("index") for error in exc.details.get("writeErrors", [])}
                for position, doc in enumerate(docs):
                    if position not in failed:
                        doc._mark_stored()
                if any(error.get("code") == 11000 for error in exc.details.get("writeErrors", [])):
                    raise DuplicateKeyError(str(exc)) from exc
                raise
            for doc in docs:
                doc._mark_stored()
        return docs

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
        before: bool = False,
    ) -> ChangeStream[Self]:
        """Stream changes to this collection: `async for change in Warn.watch(Warn.guild == 1): ...`.

        Filters match the document after the change, so deletes (which have none) only arrive without filters.
        `before=True` also delivers the document as it was before each update, replace and delete
        (`Change.before`); the collection needs `changeStreamPreAndPostImages` enabled, or the stream fails.
        Needs a replica set or sharded cluster.
        """
        options: dict[str, Any] = {"full_document": "updateLookup"}
        if before:
            options["full_document_before_change"] = "required"
        if resume_after is not None:
            options["resume_after"] = resume_after
        return ChangeStream(cls, change_pipeline(cls._where(filters), operations), options)

    @classmethod
    async def sync_indexes(cls, *, drop_extra: bool = False, recreate: bool = True, dry_run: bool = False) -> IndexDiff:
        """Create missing indexes, recreate changed ones unless `recreate=False` (and drop undeclared ones with
        `drop_extra`)."""
        return await sync_indexes(cls, drop_extra=drop_extra, recreate=recreate, dry_run=dry_run)

    @classmethod
    def declared_indexes(cls) -> list[Index]:
        """The indexes of the collection: in a polymorphic one, those of the base and every variant."""
        root = cls.__bsonix_root__
        family = [cls] if root is None else [root, *root.__bsonix_variants__.values()]
        declared: list[Index] = []
        for model in family:
            meta = getattr(model, "Meta", None)
            for index in [
                *getattr(meta, "indexes", []),
                *(
                    Index(f.key, unique=f.info.unique)
                    for f in model.__bsonix_fields__.values()
                    if f.info.index or f.info.unique
                ),
            ]:
                if index not in declared:
                    declared.append(index)
        return declared

    @guarded(itself)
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

    @guarded(itself)
    async def save(self) -> Self:
        """Validate and write the changes.

        A new document is inserted (or upserted by `_id` when it has one). A loaded one writes only the fields that
        were assigned or read as lists or embedded documents (which can change in place) with `$set`, so concurrent
        updates to other fields survive. Nothing changed, nothing is written.
        """
        if self._whole and self.pk is None:
            return await self.insert()
        self._refuse_partial(self._changed)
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

    def _refuse_partial(self, changed: Iterable[str] | None) -> None:
        # A field loaded in part would be written back without the rest of it.
        selected = self._selected
        if changed and selected is not None and (partial := sorted(k for k in changed if f"{PARTIAL}{k}" in selected)):
            raise ValueError(
                f"{type(self).__name__}.{partial[0]} was loaded in part (a nested select() or first_match()), so "
                "save() can't write it back: change it with update operators"
            )

    @guarded(itself)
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

    @guarded(false)
    async def delete(self) -> bool:
        """Delete this document by `_id`; returns whether it existed."""
        if self.pk is None:
            return False
        result = await self.__bsonix_collection__().delete_one({"_id": self.pk}, session=current_session())
        return result.deleted_count == 1

    @guarded(itself)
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


def _dispatch_reads(root: type[Document]) -> None:
    # Reads through the base build the variant its tag names. Set on the base only, so plain documents keep the
    # direct path; variants inherit it and build themselves.
    plain_from_raw = cast("Callable[..., Document]", Model.__dict__["from_raw"].inner.__func__)
    plain_builder = cast(
        "Callable[..., Callable[[dict[str, Any]], Document]]", Model.__dict__["__bsonix_builder__"].__func__
    )
    tag_field = cast("str", root.__bsonix_tag_field__)

    def from_raw(cls: type[Document], raw: dict[str, Any], *, selected: frozenset[str] | None = None) -> Document:
        if cls.__bsonix_tag__ is None:
            tag = raw.get(tag_field)
            variant = cls.__bsonix_variants__.get(tag) if isinstance(tag, str) else None
            if variant is not None:
                return plain_from_raw(variant, raw, selected=selected)
        return plain_from_raw(cls, raw, selected=selected)

    def builder(cls: type[Document], selected: frozenset[str] | None = None) -> Callable[[dict[str, Any]], Document]:
        if cls.__bsonix_tag__ is not None:
            return plain_builder(cls, selected)
        return lambda raw: from_raw(cls, raw, selected=selected)

    type.__setattr__(root, "from_raw", Guarded(classmethod(from_raw)))
    type.__setattr__(root, "__bsonix_builder__", classmethod(builder))


def _snake_case(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()
