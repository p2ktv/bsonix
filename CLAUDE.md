# bsonix

Typed async ODM on `pymongo.AsyncMongoClient`. Python 3.12+, MIT. The first user is the AutoMod bot (`~/automod`).

## Layout

- `model.py`: `ModelMeta` (`dataclass_transform`), `Model`, `EmbeddedDocument`, `@validator`, `@before_save`. Field types resolve lazily on first use.
- `fields.py`: `Field[T]` descriptor (class access: `Expr`, instance access: the stored value), `field()`.
- `expr.py`: `Expr`, `Filter`, `Sort`. `query.py`: `FindQuery`. `document.py`: `Document` CRUD. `client.py`: `connect`, `bind`, registry.
- `validation.py`: checkers compiled once per field. `codec.py`: `encode` for writes and query values.
- `session.py`: `transaction()`, `run_in_transaction()`; the session lives in a ContextVar and every driver call passes `session=current_session()`. A new driver call must too.
- `changes.py`: `Change`, `ChangeStream`, `Document.watch()`. `migrations.py`: `Migrations` with a lock document in `bsonix_migrations`.
- `bulk.py`: `Bulk` (`Document.bulk()`). `Expr.target` names the model and attribute a path ends at; updates are checked against it, so nested paths (`at()`) validate like top-level ones.
- `_selected` (from `select()`) marks a partial document: reading, validating and hooks only see the loaded keys.
- `versioning.py`: `Meta.version`, `@migrate`, `upgrade()` (called by `from_raw`, only for versioned models). `maintenance.py`: `index_diff`, `sync_indexes`, `upgrade_stored`. `cli.py`: the `bsonix` command.
- `update.py`: `Update` and `compile_updates` (checks values against the fields). `containers.py`: `ModelList`, the write-through list a `list[EmbeddedDocument]` field returns.

## Rules

- Models keep the stored dict (`_data`) as is: reads never copy or validate, writes validate.
- `_changed` is None for a document never stored (`save()` writes it whole) and a set of keys otherwise (`save()` sends `$set` for them). `Field.__set__` adds the key; `Field.__get__` adds it too when the value is a list or dict, which can change in place. Everything that loads or stores a document resets it.
- Every public type must survive Pyright strict and mypy strict. `tests/typing/check_api.py` pins inferred types and expected errors; each checker reads only its own ignore comments, so an expected error that disappears fails CI.
- `field()` must keep `init` in its signature: `dataclass_transform` needs it to exclude `_data`. The DB key is `key=`, never `alias=` (that one renames the constructor parameter).
- Models get `__slots__ = ()` from the metaclass, so a typo in an attribute name raises at runtime and in the type checker.
- Code style as in the AutoMod bot: no module docstrings, comments only for why, full annotations, no em-dashes.
- Integration tests: `scripts/mongo.sh start`, then set `BSONIX_TEST_URI` as it prints. CI runs them on a replica set too.
- Before finishing: `uv run ruff check . && uv run ruff format --check . && uv run basedpyright && uv run mypy && uv run pytest`.
