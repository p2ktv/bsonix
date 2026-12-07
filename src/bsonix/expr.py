from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any, Literal, cast, final, overload

from .codec import encode
from .update import ENTRY, Update

if TYPE_CHECKING:
    from .model import Model


# A MongoDB query document as the driver takes it.
type Query = dict[str, Any]


@final
class Filter[M: "Model"]:
    """A query on the model `M`. Combine with `&`, `|` and `~`; pass to `find`, `count` and friends."""

    __slots__ = ("query",)

    def __init__(self, query: Query) -> None:
        self.query = query

    def __and__(self, other: Filter[M]) -> Filter[M]:
        return Filter({"$and": [*_flatten("$and", self.query), *_flatten("$and", other.query)]})

    def __or__(self, other: Filter[M]) -> Filter[M]:
        return Filter({"$or": [*_flatten("$or", self.query), *_flatten("$or", other.query)]})

    def __invert__(self) -> Filter[M]:
        return Filter({"$nor": [self.query]})

    def __repr__(self) -> str:
        return f"Filter({self.query!r})"

    @staticmethod
    def raw(query: Mapping[str, Any]) -> Filter[Any]:
        """Wrap a hand-written query; the escape hatch for operators bsonix doesn't model yet."""
        return Filter(dict(query))


@final
class Sort[M: "Model"]:
    """A sort key on the model `M`: `-Model.field` or `Model.field.desc()` sorts descending."""

    __slots__ = ("direction", "key")

    def __init__(self, key: str, direction: Literal[1, -1]) -> None:
        self.key = key
        self.direction: Literal[1, -1] = direction

    def __repr__(self) -> str:
        return f"Sort({self.key!r}, {self.direction})"


@final
class Expr[T, M: "Model"]:
    """A field of the model `M` holding `T`, as `Model.field` returns it. Operators build `Filter[M]`."""

    __slots__ = ("key", "target")

    def __init__(self, key: str, target: tuple[type[Model], str] | None = None) -> None:
        self.key = key
        # The model and attribute the value belongs to, which updates check values against.
        self.target = target

    # `==` builds a filter instead of comparing, like SQLAlchemy columns.
    def __eq__(self, other: T) -> Filter[M]:  # type: ignore[override]  # pyright: ignore[reportIncompatibleMethodOverride]
        return self._op("$eq", other)

    def __ne__(self, other: T) -> Filter[M]:  # type: ignore[override]  # pyright: ignore[reportIncompatibleMethodOverride]
        return self._op("$ne", other)

    def __lt__(self, other: T) -> Filter[M]:
        return self._op("$lt", other)

    def __le__(self, other: T) -> Filter[M]:
        return self._op("$lte", other)

    def __gt__(self, other: T) -> Filter[M]:
        return self._op("$gt", other)

    def __ge__(self, other: T) -> Filter[M]:
        return self._op("$gte", other)

    def __neg__(self) -> Sort[M]:
        return Sort(self.key, -1)

    def __hash__(self) -> int:
        return hash(("bsonix.Expr", self.key))

    def __repr__(self) -> str:
        return f"Expr({self.key!r})"

    def asc(self) -> Sort[M]:
        return Sort(self.key, 1)

    def desc(self) -> Sort[M]:
        return Sort(self.key, -1)

    def in_(self, values: Iterable[T]) -> Filter[M]:
        return Filter({self.key: {"$in": [encode(value) for value in values]}})

    def not_in(self, values: Iterable[T]) -> Filter[M]:
        return Filter({self.key: {"$nin": [encode(value) for value in values]}})

    def exists(self, exists: bool = True) -> Filter[M]:
        """Whether the document has this field at all (a stored `None` counts as present)."""
        return Filter({self.key: {"$exists": exists}})

    def is_null(self) -> Filter[M]:
        """The field is `None` or missing."""
        return Filter({self.key: None})

    def matches(self, pattern: str, *, ignore_case: bool = False) -> Filter[M]:
        """A regular expression search on a string field."""
        query: Query = {"$regex": pattern}
        if ignore_case:
            query["$options"] = "i"
        return Filter({self.key: query})

    def startswith(self, prefix: str) -> Filter[M]:
        """A prefix match; uses an index on the field."""
        return Filter({self.key: {"$regex": f"^{re.escape(prefix)}"}})

    # Updates. `inc` takes number fields only and `push` and friends list fields only, checked by the type checker.

    def set(self, value: T) -> Update[M]:
        return Update("$set", self.key, value, self.target)

    def set_on_insert(self, value: T) -> Update[M]:
        """Set the field only when an upsert inserts the document."""
        return Update("$setOnInsert", self.key, value, self.target)

    def unset(self) -> Update[M]:
        """Remove the field; reads return its default afterwards. Fields without a default can't be unset."""
        return Update("$unset", self.key, None, self.target)

    def inc[N: (int, float)](self: Expr[N, M], amount: N) -> Update[M]:
        return Update("$inc", self.key, amount, self.target)

    def min(self, value: T) -> Update[M]:
        """Set the field to `value` if that is smaller than the stored one."""
        return Update("$min", self.key, value, self.target)

    def max(self, value: T) -> Update[M]:
        """Set the field to `value` if that is larger than the stored one."""
        return Update("$max", self.key, value, self.target)

    def push[I](self: Expr[list[I], M], *items: I, keep_last: int | None = None) -> Update[M]:
        """Append the items; `keep_last=n` then trims the list to its last n items (`$slice: -n`)."""
        options = None if keep_last is None else {"$slice": -keep_last}
        return Update("$push", self.key, items, self.target, options)

    def add_to_set[I](self: Expr[list[I], M], *items: I) -> Update[M]:
        """Append the items that the list doesn't hold yet."""
        return Update("$addToSet", self.key, items, self.target)

    def pull[I](self: Expr[list[I], M], *items: I) -> Update[M]:
        """Remove every occurrence of the items."""
        return Update("$pull", self.key, items, self.target)

    def pull_where[E: Model](self: Expr[list[E], M], *filters: Filter[E]) -> Update[M]:
        """Remove every item that matches the filters: `Warn.reasons.pull_where(Reason.mod == 1)`."""
        return Update("$pullWhere", self.key, compile_filters(filters), self.target)

    # Dicts.

    def entry[V](self: Expr[dict[str, V], M], name: str) -> Expr[V, M]:
        """One entry of a dict field, for keys only known at runtime: `Day.counts.entry(channel_id).inc(1)` updates
        `counts.<channel_id>`; `set` checks the value against the dict's value type."""
        if not name or "." in name or name.startswith("$"):
            raise ValueError(f"{name!r} can't be a dict key in a query or update")
        target = None if self.target is None else (self.target[0], f"{self.target[1]}{ENTRY}")
        return Expr(f"{self.key}.{name}", target)

    # Embedded documents.

    @overload
    def at[U, E: Model](self: Expr[E, M], field: Expr[U, E]) -> Expr[U, M]: ...
    # Field types are invariant, so an optional embedded field needs its own signature.
    @overload
    def at[U, E: Model](self: Expr[E | None, M], field: Expr[U, E]) -> Expr[U, M]: ...  # pyright: ignore[reportOverlappingOverload]
    def at(self, field: Expr[Any, Any]) -> Expr[Any, M]:
        """A field of the embedded document: `Warn.top.at(Reason.text) == "spam"` queries `top.text`."""
        return Expr(f"{self.key}.{field.key}", field.target)

    def each[U, E: Model](self: Expr[list[E], M], field: Expr[U, E]) -> Expr[U, M]:
        """A field of the list's items: in filters it matches when any item matches
        (`Warn.reasons.each(Reason.mod) == 1`), after `unwind()` it is the field of the one item."""
        return Expr(f"{self.key}.{field.key}", field.target)

    def matched[U, E: Model](self: Expr[list[E], M], field: Expr[U, E]) -> Expr[U, M]:
        """A field of the list item the filter matched (MongoDB's positional `$`), for updates only:
        `Warn.update_one(Warn.reasons.any(Reason.mod == 1), Warn.reasons.matched(Reason.text).set("x"))` changes the
        first item with `mod == 1`. The filter has to match on this list; values are checked like any field's."""
        return Expr(f"{self.key}.$.{field.key}", field.target)

    def first_match[E: Model](self: Expr[list[E], M]) -> Expr[list[E], M]:
        """For `select()`: load only the first item of the list the filter matched (MongoDB's positional projection),
        as a list of one. Of an embedded document holding the list, only the list is loaded then."""
        return Expr(f"{self.key}.$", self.target)

    def any[E: Model](self: Expr[list[E], M], *filters: Filter[E]) -> Filter[M]:
        """Match when one item of the list matches every filter: `Warn.reasons.any(Reason.mod == 1)`."""
        return Filter({self.key: {"$elemMatch": compile_filters(filters)}})

    def contains[I](self: Expr[list[I], M], item: I) -> Filter[M]:
        """Match when the list holds `item`."""
        return Filter({self.key: encode(item)})

    def _op(self, op: str, value: object) -> Filter[M]:
        encoded = encode(value)
        return Filter({self.key: encoded if op == "$eq" and not isinstance(encoded, dict) else {op: encoded}})


def _flatten(op: str, query: Query) -> list[Query]:
    # `a & b & c` becomes one `$and` with three parts instead of nested pairs.
    parts: object = query.get(op)
    if len(query) == 1 and isinstance(parts, list):
        return [cast("Query", part) for part in cast("list[object]", parts) if isinstance(part, dict)]
    return [query]


def compile_filters(filters: Iterable[Filter[Any]]) -> Query:
    """Merge filters into one query: one filter as is, several under `$and`."""
    queries = [f.query for f in filters]
    if not queries:
        return {}
    if len(queries) == 1:
        return queries[0]
    return {"$and": queries}
