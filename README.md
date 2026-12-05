# bsonix

A fully typed async ODM for MongoDB, built on PyMongo's native asyncio client.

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
```

- `Warn.guild` is a query expression, `warn.guild` an `int`. Type checkers (Pyright, mypy) check the constructor,
  every filter and every assignment without a plugin: `Warn.find(Warn.guild == "1")` is a type error.
- Reads wrap the stored document without copying or validating it. Writes validate types, `Annotated` constraints
  (`Ge`, `Le`, `Len`, `Regex`, ...) and `@validator` methods, and report every problem at once.
- Embedded documents (`EmbeddedDocument`), enums, literals, unions, lists and dicts.
- Python 3.12+, PyMongo 4.13+.

Status: pre-alpha (0.1). The roadmap: update operators and dirty tracking (0.2), transactions, change streams and
migrations (0.3), compiled codecs and request coalescing (0.4), JSON Schema export (0.5), stable API (1.0).

## Development

```bash
uv sync
uv run pytest                                   # unit tests
BSONIX_TEST_URI=mongodb://localhost:27017 uv run pytest tests/integration
uv run ruff check . && uv run ruff format --check .
uv run basedpyright && uv run mypy              # both strict; tests/typing pins the public types
```

MIT licensed.
