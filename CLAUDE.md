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
- `compiled.py`: per model, `__bsonix_init__` and `__bsonix_fastcheck__` are generated with `exec` at resolve time. Inline tests only decide that a value certainly passes; everything else goes to the field's checker, so errors and normalization come from one place (`validation.py`).
- `raw.py` / `schema.py`: the stored shape per model (`raw_fields`: stored key, field type, required = no default and `Meta.raw_total` not False). Runtime TypedDict (`raw_type`), Python source (`render_raw_module`, no `from __future__` import: TypedDict must see `NotRequired`), JSON Schema with the AutoMod contracts conventions (`x-bson`). An undeclared `_id` is not part of the shape. Generated source must stay ruff-format stable.
- `aggregate.py`: `Aggregation[O]` is immutable per step; `group()`/`project()` switch `O` and append a `$project` that maps to the output model's stored keys. `unwind()`/`stage()` mark the shape unknown until the next group/project.
- `loader.py`: `Loader` coalesces `get(pk)` calls of one loop tick into a `$in` query, fetched as `RawBSONDocument` and decoded once per caller. Not used inside transactions.
- Polymorphic collections: `Document.__init_subclass__(tag_field=, tag=)`; `__bsonix_root__`/`__bsonix_variants__` on `Document`, `__bsonix_tag_field__`/`__bsonix_tag__` on `Model` (the constructor stores the tag). `CollectionOps._where` scopes every filter of a variant; `_dispatch_reads` puts a dispatching `from_raw`/builder on the base only, so plain documents keep the fast path. A variant's raw shape reads only its own `Meta` (`raw._meta`).
- Partial loads: `select()` of nested paths or `first_match()` puts `PARTIAL + top` into `_selected`; `from_raw` turns that value into `PartialDict`/`PartialList` (`containers.as_partial`), so embedded models built from it get `_selected` = their present keys. `Document.save` refuses changed partial keys (`_refuse_partial`). Positional paths: `Expr.matched` (`list.$.field`, updates) and `first_match` (`list.$`, projection).
- `update.py`: `Update` and `compile_updates` (checks values against the fields). `containers.py`: `ModelList` and `ModelDict`, the write-through list and dict that `list[EmbeddedDocument]` and `dict[str, EmbeddedDocument]` fields return.

## Rules

- Models keep the stored dict (`_data`) as is: reads never copy or validate, writes validate.
- Speed (0.4, `benchmarks/wide.py --check` must pass): the stored dict is also the instance `__dict__`, and once a model resolves, plain fields (scalars, key == name) become `PlainField`, a non-data descriptor, so reads hit the dict in C. Lists, dicts, embedded models and renamed keys keep `Field`. Methods are `Guarded` (data descriptors) so stored keys can't shadow them; `Model.__setattr__` and `__getattr__` are hidden from type checkers. Reads set only `_data`, `__dict__` and `_changed = None`; `_selected` and `_whole` default via `__getattr__`. Don't allocate per document on the read path: GC work from it showed up as several percent.
- `_changed` holds the keys changed since the last check or write (None when there are none; a field's shared `frozenset({key})` for the first one): `save()` validates them and sends them with `$set`. `fields.mark()` adds keys; `Field.__get__` marks lists and dicts too, which can change in place. `_whole` makes `save()` write the whole document (new, or upgraded by `Meta.version`). Everything that loads or stores a document resets both.
- Every public type must survive Pyright strict and mypy strict. `tests/typing/check_api.py` pins inferred types and expected errors; each checker reads only its own ignore comments, so an expected error that disappears fails CI.
- `field()` must keep `init` in its signature: `dataclass_transform` needs it to exclude `_data`. The DB key is `key=`, never `alias=` (that one renames the constructor parameter).
- Models get `__slots__ = ()` from the metaclass, so a typo in an attribute name raises at runtime and in the type checker.
- Code style as in the AutoMod bot: no module docstrings, comments only for why, full annotations, no em-dashes.
- Integration tests: `scripts/mongo.sh start`, then set `BSONIX_TEST_URI` as it prints. CI runs them on a replica set too.
- Before finishing: `uv run ruff check . && uv run ruff format --check . && uv run basedpyright && uv run mypy && uv run pytest`.
