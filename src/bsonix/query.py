from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from typing import TYPE_CHECKING, Any, Self, cast, overload

from .containers import PARTIAL
from .expr import Expr, Query, Sort
from .quiet import guarded, guarded_iter, no_items, nothing, zero
from .session import current_session
from .versioning import VERSION_KEY

if TYPE_CHECKING:
    from .document import Document


class FindQuery[D: "Document"]:
    """A pending `find`: chain `sort`, `skip` and `limit`, then await `to_list()`, `first()` or iterate it."""

    __slots__ = ("_limit", "_model", "_projection", "_query", "_selected", "_skip", "_sort")

    def __init__(self, model: type[D], query: Query) -> None:
        self._model = model
        self._query = query
        self._sort: list[tuple[str, int]] = []
        self._skip = 0
        self._limit = 0
        self._selected: frozenset[str] | None = None
        self._projection: dict[str, int] | None = None

    @property
    def query(self) -> Query:
        """The filter as it is sent to MongoDB."""
        return self._query

    def sort(self, *keys: Sort[D] | Expr[Any, D]) -> Self:
        for key in keys:
            self._sort.append((key.key, key.direction) if isinstance(key, Sort) else (key.key, 1))
        return self

    def select(self, *fields: Expr[Any, D]) -> Self:
        """Load only these fields (and `_id`). Reading another one raises `MissingFieldError`; `save()` writes only
        what changed, so partial documents never overwrite the fields they lack.

        Also takes fields of embedded documents (`Warn.top.at(Reason.text)`) and `first_match()` of a list. The
        top-level field holding them is then loaded in part: reading what wasn't loaded raises too, and `save()`
        refuses to write it back, since that would drop the rest; change it with update operators."""
        keys = [f.key for f in fields]
        always = ["_id", VERSION_KEY] if self._model.__bsonix_version__ else ["_id"]
        # A polymorphic read needs the tag to build the right variant.
        if (tag_field := self._model.__bsonix_tag_field__) is not None:
            always.append(tag_field)
        partial = {f"{PARTIAL}{key.split('.', 1)[0]}" for key in keys if "." in key}
        self._selected = frozenset({*always, *(key.split(".", 1)[0] for key in keys), *partial})
        self._projection = dict.fromkeys([*always, *keys], 1)
        return self

    def skip(self, count: int) -> Self:
        self._skip = count
        return self

    def limit(self, count: int) -> Self:
        self._limit = count
        return self

    @guarded(no_items)
    async def to_list(self) -> list[D]:
        build = self._model.__bsonix_builder__(self._selected)
        return [build(raw) for raw in await self._cursor().to_list()]

    @overload
    async def raw(self) -> list[dict[str, Any]]: ...
    @overload
    async def raw[R: Mapping[str, Any]](self, shape: type[R]) -> list[R]: ...
    @guarded(no_items)
    async def raw(self, shape: object = None) -> list[Any]:
        """The documents as stored, without building models: the fastest read. `shape` only types the result,
        typically the TypedDict that `bsonix raw` generated (`WarnRaw`); nothing is checked. `_id` is left out,
        as the generated shapes have none, so the documents are JSON safe as long as their fields are."""
        return cast("list[Any]", await self._cursor(raw=True).to_list())

    @guarded(nothing)
    async def first(self) -> D | None:
        self._limit = 1
        found = await self._cursor().to_list()
        return self._model.from_raw(found[0], selected=self._selected) if found else None

    @guarded(zero)
    async def count(self) -> int:
        """Count the matching documents, honouring `skip` and `limit`."""
        options: dict[str, Any] = {}
        if self._skip:
            options["skip"] = self._skip
        if self._limit:
            options["limit"] = self._limit
        return await self._model.__bsonix_collection__().count_documents(
            self._query, session=current_session(), **options
        )

    async def __aiter__(self) -> AsyncIterator[D]:
        build = self._model.__bsonix_builder__(self._selected)
        async for raw in guarded_iter(self, "find", self._raw_items()):
            yield build(raw)

    async def _raw_items(self) -> AsyncIterator[dict[str, Any]]:
        async for raw in self._cursor():
            yield raw

    def _cursor(self, *, raw: bool = False) -> Any:  # noqa: ANN401
        projection = self._projection
        if raw:
            projection = {**(projection or {}), "_id": 0}
        return self._model.__bsonix_collection__().find(
            self._query,
            projection=projection,
            sort=self._sort or None,
            skip=self._skip,
            limit=self._limit,
            session=current_session(),
        )
