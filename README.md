# bsonix

A fully typed async ODM for MongoDB, built on PyMongo's native asyncio client.

**Docs:** https://bsonix.automod.xyz

```bash
pip install bsonix
```

```python
from typing import Annotated

from bsonix import Document, Field, Ge, Index, connect, field


class Warn(Document, collection="warns"):
    guild: Field[int] = field(index=True)
    user: Field[int]
    warns: Field[Annotated[int, Ge(0)]] = field(default=0)

    class Meta:
        indexes = [Index("guild", "user", unique=True)]


await connect("mongodb://localhost:27017", database="app", models=[Warn], create_indexes=True)

await Warn(guild=1, user=2).insert()
top = await Warn.find(Warn.guild == 1, Warn.warns >= 3).sort(-Warn.warns).limit(10).to_list()

# Atomic updates, checked against the field types: `inc` only on numbers, `push` only on lists.
await Warn.update_one((Warn.guild == 1) & (Warn.user == 2), Warn.warns.inc(1), upsert=True)

# `save()` writes only what changed, with `$set`.
warn = await Warn.get(pk)
warn.warns = 0
await warn.save()
```

- `Warn.guild` is a query expression, `warn.guild` an `int`. Type checkers (Pyright, mypy) check the constructor,
  every filter and every assignment without a plugin: `Warn.find(Warn.guild == "1")` is a type error.
- Reads wrap the stored document without copying or validating it. Writes validate types, `Annotated` constraints
  (`Ge`, `Le`, `Len`, `Regex`, ...) and `@validator` methods, and report every problem at once.
- Update operators (`set`, `unset`, `inc`, `min`, `max`, `push`, `add_to_set`, `pull`) for `update_one`,
  `update_many`, `find_one_and_update` and `doc.update(...)`. Upserts fill in the defaults of the fields they
  don't set.
- `save()` tracks changes: a loaded document writes only the fields that were assigned, or read as lists or
  embedded documents (which can change in place), so concurrent updates to other fields survive.
- Embedded fields and arrays in queries and updates: `Warn.top.at(Reason.text) == "spam"`,
  `Warn.reasons.any(Reason.mod == 1)`, `Warn.reasons.each(Reason.mod) == 1`, `Warn.top.at(Reason.text).set("x")`.
- Dict fields with keys known only at runtime: `Day.counts.entry(channel_id).inc(1)` updates `counts.<id>`, and
  `set` checks the value against the dict's value type.
- Typed aggregation: the output shape is a declared model, and filters after `group()` are on it.

  ```python
  class PerGuild(EmbeddedDocument):
      guild: Field[int]
      total: Field[int]


  rows = await (
      Warn.aggregate()
      .match(Warn.warns > 0)
      .group(PerGuild, by=Warn.guild, total=Sum(Warn.warns))
      .match(PerGuild.total >= 10)
      .to_list()
  )  # list[PerGuild]
  ```

  Accumulators: `Sum`, `Count`, `Avg`, `Min`, `Max`, `First`, `Last`, `Push`, `AddToSet`; stages `match`, `sort`,
  `skip`, `limit`, `sample`, `unwind`, `group`, `project`, and `stage({...})` for anything else.
- The stored shape as TypedDicts: `bsonix raw app.models -o app/models_raw.py` writes `WarnRaw` and friends
  (`--check` fails on stale files, for CI), and `Warn.find(...).raw(WarnRaw)` reads `list[WarnRaw]` without
  building models. `Meta.raw_name` and `Meta.raw_total = False` match existing TypedDicts.
- `field(default=None, omit_none=True)`: None means "no key". Assigning None removes it (`save()` and `.set(None)`
  send `$unset`), so `exists(False)` queries keep working, and the stored shape is `NotRequired[X]`.
  `bsonix schema app.models` writes JSON Schema (Draft 2020-12, constraints included).
- `select()` loads only some fields; reading another raises instead of showing a default, and `save()` never
  overwrites what wasn't loaded. `bulk()` sends many writes in one round trip.
- `class Note(Document, errors="quiet")`: a database error (connection, timeout, server) becomes the empty result of
  the call (`[]`, `None`, `0`, `False`, the document itself for `insert()`/`save()`), logged and passed to
  `on_error(listener)`. Duplicate keys, validation errors and calls inside a transaction still raise, and
  `with raising():` turns it off for a block.
- Transactions without passing sessions around: every call inside `async with transaction():` joins it.
  `run_in_transaction(fn)` retries on transient errors.
- Change streams: `async for change in Warn.watch(Warn.guild == 1)` yields typed `Change[Warn]` objects,
  resumable with `resume_after=change.token`.
- Migrations: numbered steps applied once per database, with a lock so processes starting together don't race.
  Per document: `Meta.version` plus `@migrate(n)` steps upgrade old documents as they are read.
- CLI: `bsonix indexes app.models` reports index drift (exit 1, for CI) and fixes it with `--apply`;
  `bsonix migrate app.migrations` and `bsonix upgrade app.models` run migrations and rewrite old documents.
- Embedded documents (`EmbeddedDocument`), enums, literals, unions, lists and dicts.
- Polymorphic collections: variants of a base model share one collection (`tag_field=`, `tag=`); reads build
  the right variant, and each variant's queries and writes only see its own documents.
- Fast: reads of plain fields go straight to the stored dict in C. With 50 fields, reading 5000 documents costs
  about 5-7% more than raw PyMongo and is 3.7x faster than Beanie; writes (with full validation) are 2.5x
  faster than Beanie, as each model compiles its constructor and checks to straight-line code.
  `get(pk)` calls in the same event loop tick share one query: 1000 concurrent gets over 50 ids take 14 ms
  instead of 121 ms. Numbers from `benchmarks/` on a local MongoDB 8.0; CI runs them on every change.
- Python 3.12+, PyMongo 4.13+.

Status: pre-alpha (0.5). Next: a real application on it, then a stable API (1.0).

## Development

```bash
uv sync
uv run pytest                                   # unit tests
scripts/mongo.sh start                          # downloads MongoDB once, starts a one-node replica set
BSONIX_TEST_URI="mongodb://127.0.0.1:27027/?replicaSet=rs0" uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run basedpyright && uv run mypy              # both strict; tests/typing pins the public types
```

MIT licensed.
