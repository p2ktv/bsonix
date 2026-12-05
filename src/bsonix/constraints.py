from __future__ import annotations

import re
from collections.abc import Sized
from dataclasses import dataclass, field
from typing import Protocol, cast


class Constraint(Protocol):
    """Metadata in `Annotated[...]` that checks a value after its type; returns an error message or None."""

    def check(self, value: object) -> str | None: ...


@dataclass(frozen=True, slots=True)
class Ge:
    """Greater than or equal to `bound`."""

    bound: float

    def check(self, value: object) -> str | None:
        return None if _number(value) >= self.bound else f"must be >= {self.bound}"


@dataclass(frozen=True, slots=True)
class Gt:
    """Greater than `bound`."""

    bound: float

    def check(self, value: object) -> str | None:
        return None if _number(value) > self.bound else f"must be > {self.bound}"


@dataclass(frozen=True, slots=True)
class Le:
    """Less than or equal to `bound`."""

    bound: float

    def check(self, value: object) -> str | None:
        return None if _number(value) <= self.bound else f"must be <= {self.bound}"


@dataclass(frozen=True, slots=True)
class Lt:
    """Less than `bound`."""

    bound: float

    def check(self, value: object) -> str | None:
        return None if _number(value) < self.bound else f"must be < {self.bound}"


@dataclass(frozen=True, slots=True)
class Len:
    """A length between `min` and `max` (inclusive) for strings, lists and dicts."""

    min: int = 0
    max: int | None = None

    def check(self, value: object) -> str | None:
        if not isinstance(value, str | list | dict | tuple | bytes):
            return "has no length"
        size = len(cast("Sized", value))
        if size < self.min:
            return (
                f"must have at least {self.min} items"
                if not isinstance(value, str)
                else f"must be at least {self.min} characters"
            )
        if self.max is not None and size > self.max:
            return (
                f"must have at most {self.max} items"
                if not isinstance(value, str)
                else f"must be at most {self.max} characters"
            )
        return None


@dataclass(frozen=True, slots=True)
class Regex:
    """A string matching `pattern` (searched, so anchor it with ^ and $ for a full match)."""

    pattern: str
    flags: int = 0
    _compiled: re.Pattern[str] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_compiled", re.compile(self.pattern, self.flags))

    def check(self, value: object) -> str | None:
        if not isinstance(value, str):
            return "must be a string"
        return None if self._compiled.search(value) else f"must match {self.pattern!r}"


def _number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError("not a number")
    return value
