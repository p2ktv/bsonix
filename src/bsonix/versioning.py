from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any, cast

from .descriptors import Guarded
from .errors import BsonixError

if TYPE_CHECKING:
    from .model import Model

# Where a versioned model stores the version of each document.
VERSION_KEY = "_v"
_MIGRATE_ATTR = "__bsonix_migrate__"

type Step = Callable[[dict[str, Any]], None]


def migrate[F: Callable[..., Any]](from_version: int) -> Callable[[F], F]:
    """Mark a static method that turns a stored document of `from_version` into the next version, in place.

        class Warn(Document):
            class Meta:
                version = 1

            @migrate(0)
            @staticmethod
            def _reason_list(raw: dict[str, Any]) -> None:
                raw["reasons"] = [raw.pop("reason")]

    Documents written before versioning have version 0. Reads upgrade documents as they load them (the next
    `save()` writes the whole upgraded document); `bsonix upgrade` rewrites all stored ones.
    """

    def mark(func: F) -> F:
        setattr(_unwrap(func), _MIGRATE_ATTR, from_version)
        return func

    return mark


def collect_steps(cls: type[Model], version: int) -> dict[int, Step]:
    steps: dict[int, Step] = {}
    for klass in reversed(cls.__mro__):
        for value in vars(klass).values():
            func = _unwrap(value)
            tag = getattr(func, _MIGRATE_ATTR, None)
            if isinstance(tag, int):
                steps[tag] = cast("Step", func)
    missing = [step for step in range(version) if step not in steps]
    if missing:
        raise TypeError(f"{cls.__name__} has Meta.version = {version} but no @migrate for version(s) {missing}")
    return steps


def _unwrap(value: object) -> object:
    if isinstance(value, Guarded):
        value = cast("object", value.inner)
    if isinstance(value, staticmethod):
        return cast("object", value.__func__)
    return value


def upgrade(cls: type[Model], raw: dict[str, Any]) -> bool:
    """Bring a stored document up to the model's version in place; returns whether it changed."""
    version = cls.__bsonix_version__
    current = raw.get(VERSION_KEY, 0)
    if current == version:
        return False
    if not isinstance(current, int) or current > version:
        raise BsonixError(f"{cls.__name__} {raw.get('_id')!r} has version {current!r}, newer than {version}")
    cls.__bsonix_resolve__()
    for step in range(current, version):
        cls.__bsonix_steps__[step](raw)
    raw[VERSION_KEY] = version
    return True
