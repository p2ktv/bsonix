from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any, ClassVar, Self

from pymongo.asynchronous.collection import AsyncCollection
from pymongo.errors import DuplicateKeyError as PyMongoDuplicateKeyError

from .client import collection_of
from .errors import DocumentNotFound, DuplicateKeyError
from .expr import Filter, compile_filters
from .index import Index
from .model import Model, is_coroutine_function
from .query import FindQuery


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
        raw = await cls.__bsonix_collection__().find_one(compile_filters(filters))
        return None if raw is None else cls.from_raw(raw)

    @classmethod
    async def get(cls, pk: object) -> Self:
        """Return the document with this `_id`; raise `DocumentNotFound` if there is none."""
        raw = await cls.__bsonix_collection__().find_one({"_id": pk})
        if raw is None:
            raise DocumentNotFound(f"No {cls.__name__} with _id {pk!r}")
        return cls.from_raw(raw)

    @classmethod
    async def count(cls, *filters: Filter[Self]) -> int:
        return await cls.__bsonix_collection__().count_documents(compile_filters(filters))

    @classmethod
    async def delete_many(cls, *filters: Filter[Self]) -> int:
        """Delete every matching document and return how many went. Without filters nothing is deleted."""
        if not filters:
            raise ValueError("delete_many() needs a filter; use Filter.raw({}) to delete everything")
        result = await cls.__bsonix_collection__().delete_many(compile_filters(filters))
        return result.deleted_count

    @classmethod
    async def insert_many(cls, documents: Iterable[Self]) -> list[Self]:
        docs = list(documents)
        for doc in docs:
            await doc._before_save()
        if docs:
            try:
                await cls.__bsonix_collection__().insert_many([doc._data for doc in docs], ordered=False)
            except PyMongoDuplicateKeyError as exc:
                raise DuplicateKeyError(str(exc)) from exc
        return docs

    @classmethod
    async def sync_indexes(cls) -> list[str]:
        """Create the declared indexes; MongoDB skips the ones that already exist. Returns their names."""
        indexes = [index.to_model() for index in cls.declared_indexes()]
        return await cls.__bsonix_collection__().create_indexes(indexes) if indexes else []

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
            result = await self.__bsonix_collection__().insert_one(self._data)
        except PyMongoDuplicateKeyError as exc:
            raise DuplicateKeyError(str(exc)) from exc
        self._data["_id"] = result.inserted_id
        return self

    async def save(self) -> Self:
        """Validate and write the whole document: insert it the first time, replace it by `_id` afterwards."""
        if self.pk is None:
            return await self.insert()
        await self._before_save()
        try:
            await self.__bsonix_collection__().replace_one({"_id": self.pk}, self._data, upsert=True)
        except PyMongoDuplicateKeyError as exc:
            raise DuplicateKeyError(str(exc)) from exc
        return self

    async def delete(self) -> bool:
        """Delete this document by `_id`; returns whether it existed."""
        if self.pk is None:
            return False
        result = await self.__bsonix_collection__().delete_one({"_id": self.pk})
        return result.deleted_count == 1

    async def reload(self) -> Self:
        """Replace the local values with the stored ones."""
        fresh = await type(self).get(self.pk)
        object.__setattr__(self, "_data", fresh._data)
        return self

    async def _before_save(self) -> None:
        type(self).__bsonix_resolve__()
        for hook in type(self).__bsonix_hooks__.get("before_save", []):
            if is_coroutine_function(hook):
                await hook(self)
            else:
                hook(self)
        self.validate()


def _snake_case(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()
