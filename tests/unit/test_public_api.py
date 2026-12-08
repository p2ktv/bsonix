from __future__ import annotations

import bsonix

# The 1.x public API (see the versioning docs). Removing or renaming a name here is a breaking change: it needs a
# deprecation first and a major release.
PUBLIC = {
    "Accumulator",
    "AddToSet",
    "Aggregation",
    "Avg",
    "BsonixError",
    "Bulk",
    "BulkResult",
    "Change",
    "ChangeStream",
    "Count",
    "Document",
    "DocumentNotFound",
    "DuplicateKeyError",
    "EmbeddedDocument",
    "Expr",
    "Field",
    "Filter",
    "FindQuery",
    "First",
    "Ge",
    "Gt",
    "Index",
    "IndexDiff",
    "JsonObject",
    "JsonValue",
    "Last",
    "Le",
    "Len",
    "Lt",
    "Max",
    "Migration",
    "MigrationLockedError",
    "Migrations",
    "Min",
    "MissingFieldError",
    "Model",
    "NotConnectedError",
    "Operation",
    "Push",
    "Regex",
    "Sort",
    "Sum",
    "Update",
    "ValidationError",
    "before_save",
    "bind",
    "connect",
    "current_session",
    "disconnect",
    "field",
    "index_diff",
    "json_schema",
    "migrate",
    "on_error",
    "raising",
    "raw_name",
    "raw_type",
    "render_raw_module",
    "run_in_transaction",
    "sync_indexes",
    "transaction",
    "upgrade_stored",
    "validator",
}


def test_public_names_stay_exported() -> None:
    exported = {name for name in vars(bsonix) if not name.startswith("_")}
    assert PUBLIC - exported == set()


def test_new_exports_are_added_on_purpose() -> None:
    exported = {name for name in vars(bsonix) if not name.startswith("_") and not _is_submodule(name)}
    assert exported - PUBLIC == set()


def _is_submodule(name: str) -> bool:
    return type(getattr(bsonix, name)).__name__ == "module"
