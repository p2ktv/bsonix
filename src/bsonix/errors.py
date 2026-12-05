from __future__ import annotations


class BsonixError(Exception):
    """Base class of every error bsonix raises."""


class NotConnectedError(BsonixError):
    """A model was used before `connect()` registered it."""


class DocumentNotFound(BsonixError):
    """`get()` found no document."""


class DuplicateKeyError(BsonixError):
    """A write hit a unique index."""


class ValidationError(BsonixError, ValueError):
    """A value doesn't match its field's type or constraints. `errors` lists every problem as (path, message)."""

    def __init__(self, model: str, errors: list[tuple[str, str]]) -> None:
        self.model = model
        self.errors = errors
        lines = "\n".join(f"  {path}: {message}" for path, message in errors)
        super().__init__(f"{len(errors)} validation error(s) for {model}\n{lines}")


class MissingFieldError(BsonixError, AttributeError):
    """A stored document lacks a field that has no default."""


class MigrationLockedError(BsonixError):
    """Another process held the migration lock for longer than `apply()` waited."""
