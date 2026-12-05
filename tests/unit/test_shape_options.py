from __future__ import annotations

import typing
from collections.abc import AsyncIterator
from typing import Any, cast

import pytest

from bsonix import (
    Document,
    EmbeddedDocument,
    Field,
    JsonObject,
    JsonValue,
    bind,
    disconnect,
    field,
    json_schema,
    raw_type,
    render_raw_module,
)
from tests.fakes import FakeDatabase


class Legacy(Document, collection="legacy", upsert_defaults=False):
    id: Field[str]
    total: Field[int] = field(default=0, required=True)
    note: Field[str] = field(default="")
    data: Field[JsonObject] = field(default_factory=dict)
    extra: Field[str] = field(required=False)


@pytest.fixture
async def db() -> AsyncIterator[FakeDatabase]:
    fake = FakeDatabase()
    bind(cast("Any", fake), [Legacy])
    yield fake
    await disconnect()


def test_required_overrides_the_default_rule() -> None:
    td = raw_type(Legacy)
    assert getattr(td, "__required_keys__") == frozenset({"id", "total"})  # noqa: B009
    assert "    total: int\n" in render_raw_module([Legacy])


def test_json_aliases_keep_their_names() -> None:
    source = render_raw_module([Legacy])
    assert "from bsonix.json import JsonObject" in source
    assert "    data: NotRequired[JsonObject]" in source
    assert json_schema(Legacy)["properties"]["data"] == {"type": "object", "additionalProperties": {}}
    assert typing.get_type_hints(raw_type(Legacy))["data"] is JsonObject
    value: JsonValue = {"a": [1, None]}
    assert Legacy(id="x", extra="e", data={"v": value}).to_raw()["data"] == {"v": {"a": [1, None]}}


async def test_upserts_without_defaults(db: FakeDatabase) -> None:
    await Legacy.update_one(Legacy.id == "a", Legacy.note.set("n"), upsert=True)
    method, args, _ = db["legacy"].calls[-1]
    assert (method, args[1]) == ("update_one", {"$set": {"note": "n"}})


class Shared(EmbeddedDocument):
    text: Field[str]

    class Meta:
        raw_name = "SharedDict"
        raw_module = "app.shapes"


class Owner(Document, collection="owners"):
    shared: Field[Shared]


def test_raw_module_imports_the_shape() -> None:
    source = render_raw_module([Owner])
    assert "from app.shapes import SharedDict" in source
    assert "class SharedDict" not in source
    assert "    shared: SharedDict\n" in source


class Node(EmbeddedDocument):
    label: Field[str]
    children: Field[list[Node]] = field(default_factory=list)


class Tree(Document, collection="trees"):
    root: Field[Node]


def test_recursive_models() -> None:
    hints = typing.get_type_hints(raw_type(Node))
    assert typing.get_args(hints["children"])[0] is raw_type(Node)
    source = render_raw_module([Tree])
    assert 'children: NotRequired[list["NodeRaw"]]' in source
    namespace: dict[str, object] = {}
    exec(source, namespace)
    assert json_schema(Tree)["$defs"]["NodeRaw"]["properties"]["children"]["items"] == {"$ref": "#/$defs/NodeRaw"}
