from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import Any

from pymongo import ASCENDING, DESCENDING, IndexModel

from .expr import Expr, Filter, Sort


@dataclass(frozen=True, slots=True, init=False)
class Index:
    """An index declared in a document's `Meta.indexes`. Keys are field names, `Model.field` or `-Model.field`."""

    keys: tuple[tuple[str, int], ...]
    unique: bool
    sparse: bool
    ttl: datetime.timedelta | None
    name: str | None
    # Only documents matching this query are indexed (`partialFilterExpression`), e.g. one open item per guild.
    partial: dict[str, Any] | None

    def __init__(
        self,
        *keys: str | Expr[Any, Any] | Sort[Any],
        unique: bool = False,
        sparse: bool = False,
        ttl: datetime.timedelta | None = None,
        name: str | None = None,
        partial: Filter[Any] | None = None,
    ) -> None:
        if not keys:
            raise ValueError("An index needs at least one key")
        if ttl is not None and len(keys) != 1:
            raise ValueError("A TTL index has exactly one key")
        object.__setattr__(self, "keys", tuple(_key(key) for key in keys))
        object.__setattr__(self, "unique", unique)
        object.__setattr__(self, "sparse", sparse)
        object.__setattr__(self, "ttl", ttl)
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "partial", None if partial is None else partial.query)

    def to_model(self) -> IndexModel:
        options: dict[str, Any] = {"unique": self.unique, "sparse": self.sparse}
        if self.ttl is not None:
            options["expireAfterSeconds"] = int(self.ttl.total_seconds())
        if self.name is not None:
            options["name"] = self.name
        if self.partial is not None:
            options["partialFilterExpression"] = self.partial
        return IndexModel(list(self.keys), **options)


def _key(key: str | Expr[Any, Any] | Sort[Any]) -> tuple[str, int]:
    if isinstance(key, Sort):
        return key.key, ASCENDING if key.direction == 1 else DESCENDING
    if isinstance(key, Expr):
        return key.key, ASCENDING
    if key.startswith("-"):
        return key[1:], DESCENDING
    return key, ASCENDING
