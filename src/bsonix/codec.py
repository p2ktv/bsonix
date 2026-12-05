from __future__ import annotations

import datetime
import enum
from collections.abc import Iterable, Mapping
from typing import Any, cast

from bson import ObjectId

# Stored as they are; checked first because nearly every value is one of these.
_PLAIN: frozenset[type] = frozenset({str, int, float, bool, type(None), datetime.datetime, ObjectId, bytes})


def encode(value: object) -> Any:  # noqa: ANN401
    """Return `value` as the driver stores it: models become their documents, enums their values."""
    if value.__class__ in _PLAIN:
        return value
    raw = getattr(value, "_data", None)
    if raw is not None and hasattr(type(value), "__bsonix_fields__"):
        return raw
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, list | tuple | set | frozenset):
        return [encode(item) for item in cast("Iterable[object]", value)]
    if isinstance(value, Mapping):
        return {key: encode(item) for key, item in cast("Mapping[str, object]", value).items()}
    return value
