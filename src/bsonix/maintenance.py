from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pymongo import ReplaceOne

from .session import current_session
from .versioning import VERSION_KEY

if TYPE_CHECKING:
    from .document import Document
    from .index import Index


@dataclass(frozen=True, slots=True)
class IndexDiff:
    """How the indexes in the database differ from the declared ones, matched by name."""

    missing: tuple[Index, ...]
    # Declared and present under the same name, but with other keys or options; recreated by `sync_indexes`.
    changed: tuple[Index, ...]
    # Present but not declared (`_id_` aside); dropped only with `drop_extra`.
    extra: tuple[str, ...]

    @property
    def clean(self) -> bool:
        return not (self.missing or self.changed or self.extra)

    def describe(self) -> list[str]:
        return [
            *(f"+ {index_name(index)}" for index in self.missing),
            *(f"~ {index_name(index)}" for index in self.changed),
            *(f"- {name}" for name in self.extra),
        ]


def index_name(index: Index) -> str:
    return index.name or "_".join(f"{key}_{direction}" for key, direction in index.keys)


def _signature(index: Index) -> tuple[object, ...]:
    ttl = int(index.ttl.total_seconds()) if index.ttl is not None else None
    return (index.keys, index.unique, index.sparse, ttl, index.partial)


def _stored_signature(info: dict[str, Any]) -> tuple[object, ...]:
    keys = tuple((str(key), int(direction)) for key, direction in info["key"])
    partial = info.get("partialFilterExpression")
    return (
        keys,
        bool(info.get("unique")),
        bool(info.get("sparse")),
        info.get("expireAfterSeconds"),
        None if partial is None else dict(partial),
    )


async def index_diff(model: type[Document]) -> IndexDiff:
    existing: Mapping[str, dict[str, Any]] = await model.__bsonix_collection__().index_information()
    declared = {index_name(index): index for index in model.declared_indexes()}
    return IndexDiff(
        missing=tuple(index for name, index in declared.items() if name not in existing),
        changed=tuple(
            index
            for name, index in declared.items()
            if name in existing and _stored_signature(existing[name]) != _signature(index)
        ),
        extra=tuple(name for name in existing if name != "_id_" and name not in declared),
    )


async def sync_indexes(
    model: type[Document], *, drop_extra: bool = False, recreate: bool = True, dry_run: bool = False
) -> IndexDiff:
    """Make the indexes match the declared ones and return what differed. `dry_run` only reports.

    `recreate=False` only creates missing indexes and leaves changed ones alone: for application startup, where
    rebuilding a large index unannounced would hurt.
    """
    diff = await index_diff(model)
    if dry_run:
        return diff
    collection = model.__bsonix_collection__()
    rebuild = diff.changed if recreate else ()
    for index in rebuild:
        await collection.drop_index(index_name(index))
    create = [index.to_model() for index in (*diff.missing, *rebuild)]
    if create:
        await collection.create_indexes(create)
    if drop_extra:
        for name in diff.extra:
            await collection.drop_index(name)
    return diff


async def upgrade_stored(model: type[Document], *, batch_size: int = 500, dry_run: bool = False) -> int:
    """Rewrite every stored document below the model's `Meta.version`; returns how many (would) change.

    Each upgraded document is validated, and replaced only if nobody upgraded it in the meantime.
    """
    version = model.__bsonix_version__
    if not version:
        return 0
    collection = model.__bsonix_collection__()
    outdated = {"$or": [{VERSION_KEY: {"$lt": version}}, {VERSION_KEY: {"$exists": False}}]}
    if dry_run:
        return await collection.count_documents(outdated, session=current_session())
    done = 0
    batch: list[ReplaceOne[dict[str, Any]]] = []
    async for raw in collection.find(outdated, batch_size=batch_size, session=current_session()):
        before = raw.get(VERSION_KEY)
        document = model.from_raw(raw).validate()
        guard = {VERSION_KEY: before} if before is not None else {VERSION_KEY: {"$exists": False}}
        batch.append(ReplaceOne({"_id": document.pk, **guard}, document.to_raw()))
        if len(batch) >= batch_size:
            done += (await collection.bulk_write(batch, ordered=False, session=current_session())).modified_count
            batch = []
    if batch:
        done += (await collection.bulk_write(batch, ordered=False, session=current_session())).modified_count
    return done
