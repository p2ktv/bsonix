from __future__ import annotations

import asyncio
import copy
from typing import TYPE_CHECKING, Any, cast

import bson
from bson.codec_options import CodecOptions
from bson.raw_bson import RawBSONDocument

if TYPE_CHECKING:
    from .document import Document

# Ids per query; MongoDB takes far more, but one slow batch shouldn't hold up thousands of callers.
_BATCH = 500


class Loader:
    """Coalesces `get(pk)` calls that arrive in the same event loop tick into one `$in` query (singleflight for the
    same pk included). Each caller still gets a document of its own, decoded from the shared raw bytes."""

    __slots__ = ("_model", "_pending")

    def __init__(self, model: type[Document]) -> None:
        self._model = model
        self._pending: dict[Any, asyncio.Future[dict[str, Any] | None]] | None = None

    async def load(self, pk: object) -> dict[str, Any] | None:
        pending = self._pending
        if pending is None:
            pending = self._pending = {}
            asyncio.get_running_loop().call_soon(self._flush)
        future = pending.get(pk)
        if future is None:
            future = pending[pk] = asyncio.get_running_loop().create_future()
        # Shielded: one caller giving up must not cancel the load the others wait for.
        raw = await asyncio.shield(future)
        return _own_copy(raw, self._model.__bsonix_collection__().codec_options)

    def _flush(self) -> None:
        pending, self._pending = self._pending or {}, None
        items = list(pending.items())
        for start in range(0, len(items), _BATCH):
            task = asyncio.ensure_future(self._fetch(dict(items[start : start + _BATCH])))
            _running.add(task)
            task.add_done_callback(_running.discard)

    async def _fetch(self, futures: dict[Any, asyncio.Future[dict[str, Any] | None]]) -> None:
        collection = self._model.__bsonix_collection__()
        try:
            raw = collection.with_options(codec_options=_raw_options(collection.codec_options))
            found = {doc["_id"]: doc for doc in await raw.find({"_id": {"$in": list(futures)}}).to_list()}
        except BaseException as exc:
            for future in futures.values():
                if not future.done():
                    future.set_exception(exc)
            if not isinstance(exc, Exception):
                raise
            return
        for pk, future in futures.items():
            if not future.done():
                future.set_result(found.get(pk))


# Keeps flush tasks alive until they finish; the loop only holds weak references to tasks.
_running: set[asyncio.Task[None]] = set()


def _raw_options(options: CodecOptions[Any]) -> CodecOptions[Any]:
    return options.with_options(document_class=RawBSONDocument)


def _own_copy(raw: Any, options: CodecOptions[Any]) -> dict[str, Any] | None:  # noqa: ANN401
    if raw is None:
        return None
    if isinstance(raw, RawBSONDocument):
        plain: CodecOptions[dict[str, Any]] = options.with_options(document_class=dict)
        # pymongo's stub leaves `array` unparameterized in `decode`'s signature.
        return bson.decode(raw.raw, codec_options=plain)  # pyright: ignore[reportUnknownMemberType]
    # Backends without raw BSON (test fakes) hand out shared dicts.
    return cast("dict[str, Any]", copy.deepcopy(raw))
