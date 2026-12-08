from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Self, cast

from .expr import Query
from .session import current_session

if TYPE_CHECKING:
    from types import TracebackType

    from .document import Document

type Operation = Literal["insert", "update", "replace", "delete"]
_OPERATIONS: tuple[Operation, ...] = ("insert", "update", "replace", "delete")


@dataclass(frozen=True, slots=True)
class Change[D: "Document"]:
    """One change to a document of the watched collection."""

    operation: Operation
    pk: Any
    # The document after the change; None for a delete, or when it was deleted before the lookup.
    document: D | None
    # The document before the change, on streams opened with `watch(before=True)`; None for an insert.
    before: D | None
    # For updates: the changed and removed fields by their stored keys.
    updated: Mapping[str, Any]
    removed: tuple[str, ...]
    # Pass to `watch(resume_after=...)` to continue after this change, after a restart say.
    token: Mapping[str, Any]


class ChangeStream[D: "Document"]:
    """The changes `Document.watch()` delivers. Iterate it with `async for`; use `async with` to close it."""

    __slots__ = ("_model", "_options", "_pipeline", "_stream")

    def __init__(self, model: type[D], pipeline: list[Query], options: dict[str, Any]) -> None:
        self._model = model
        self._pipeline = pipeline
        self._options = options
        self._stream: Any = None

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        await self.close()

    async def close(self) -> None:
        if self._stream is not None:
            await self._stream.close()
            self._stream = None

    async def __aiter__(self) -> AsyncIterator[Change[D]]:
        collection = self._model.__bsonix_collection__()
        self._stream = await collection.watch(self._pipeline, session=current_session(), **self._options)
        build = self._model.from_raw
        async for event in self._stream:
            raw = cast("dict[str, Any]", event)
            operation = raw.get("operationType")
            if operation == "invalidate":
                return
            if operation not in _OPERATIONS:
                continue
            full = raw.get("fullDocument")
            previous = raw.get("fullDocumentBeforeChange")
            description = cast("dict[str, Any]", raw.get("updateDescription") or {})
            yield Change(
                operation=operation,
                pk=cast("dict[str, Any]", raw.get("documentKey") or {}).get("_id"),
                document=build(cast("dict[str, Any]", full)) if isinstance(full, dict) else None,
                before=build(cast("dict[str, Any]", previous)) if isinstance(previous, dict) else None,
                updated=cast("dict[str, Any]", description.get("updatedFields") or {}),
                removed=tuple(cast("list[str]", description.get("removedFields") or [])),
                token=cast("dict[str, Any]", raw["_id"]),
            )


def change_pipeline(query: Query, operations: Sequence[Operation] | None) -> list[Query]:
    """The `$match` stage for a filter on the document after the change and the wanted operations."""
    match: Query = {}
    if query:
        match.update(_on_full_document(query))
    if operations is not None:
        match["operationType"] = {"$in": list(operations)}
    return [{"$match": match}] if match else []


def _on_full_document(query: Query) -> Query:
    out: Query = {}
    for key, value in query.items():
        if key in ("$and", "$or", "$nor"):
            out[key] = [_on_full_document(part) for part in cast("list[Query]", value)]
        elif key.startswith("$"):
            raise ValueError(f"watch() can't filter with {key}; filter on fields instead")
        else:
            out[f"fullDocument.{key}"] = value
    return out
