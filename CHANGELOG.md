# Changelog

bsonix follows [Semantic Versioning](https://semver.org). What counts as the public API and how deprecations work:
https://bsonix.automod.xyz/docs/versioning

## 1.0.0

The first stable release. The public API is everything exported from `bsonix` plus the `bsonix` command, and it
follows the versioning policy from here on.

Since 0.5:

- Positional updates and projections: `Expr.matched` (`list.$.field`) and `first_match()`.
- `select()` of nested fields. Partial documents refuse to save keys they didn't load.
- `watch(before=True)` delivers the previous document in `Change.before`.
- `array_filters` on `update_one` and `update_many`, for raw updates with filtered positions (`$[name]`).
- Polymorphic collections: `Document` subclasses with `tag_field=` and `tag=`.
- `dict[str, EmbeddedDocument]` fields return models.
- `BulkResult.upserted_at`: the positions of upserts that inserted.
- `Expr.entry()` for one key of a dict field, chainable for nested dicts.
- `errors="quiet"` models return the empty result on database errors; `raising()` and `on_error()`.
- `Update.pipeline` for values computed from the stored document.
- Partial indexes (`Index(partial=Filter)`), `Meta.raw_module`, `field(required=...)`, `upsert_defaults=False`.
- `delete_one`, `find_one_and_delete`, `distinct`, `replace_one`, `set_on_insert`, `push(keep_last=)`,
  `pull_where` and `Update.raw`.
- `Operation` (the kind of a `Change`) is exported.

Fixes:

- `set()` on a nested dict entry (`entry("a").entry("b")`) failed with a `KeyError`.
- `insert_many` raises `DuplicateKeyError` and keeps what it inserted.
- `Expr.at()` on required embedded fields type-checks.
- Optional lists of embedded documents are read as models.
- Models that contain themselves no longer recurse forever in `raw_type` and `bsonix raw`.

## 0.5.0

Typed aggregation builder, stored shapes as TypedDicts and Python modules (`bsonix raw`), JSON Schema export,
`omit_none` fields, `sync_indexes(recreate=False)`.

## 0.4.0

Read path without copies or validation, compiled constructors and checks, `get()` calls coalesced into one query.

## 0.3.0

Transactions, typed change streams, locked numbered migrations, document versions with `@migrate`, index diff and
the `bsonix` CLI.

## 0.2.0

Typed update operators, change-tracking `save()`, write-through embedded lists, nested and array expressions,
`select()` and `bulk()`.

## 0.1.0

Typed models, filters, CRUD, validation and indexes.
