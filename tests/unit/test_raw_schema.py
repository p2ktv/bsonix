from __future__ import annotations

import typing
from pathlib import Path

import pytest

from bsonix import EmbeddedDocument, Field, field, json_schema, raw_name, raw_type, render_raw_module
from bsonix.cli import main
from tests import models_raw
from tests.models import Config, Note, Reason, Warn


class Legacy(EmbeddedDocument):
    id: Field[str]
    tags: Field[list[str]] = field(default_factory=list)

    class Meta:
        raw_name = "LegacyDict"
        raw_total = False


class Odd(EmbeddedDocument):
    kind: Field[str] = field(key="class")


def _required(td: type) -> frozenset[str]:
    keys: frozenset[str] = getattr(td, "__required_keys__")  # noqa: B009
    return keys


def _optional(td: type) -> frozenset[str]:
    keys: frozenset[str] = getattr(td, "__optional_keys__")  # noqa: B009
    return keys


def test_raw_type_follows_the_stored_keys() -> None:
    hints = typing.get_type_hints(raw_type(Warn))
    assert list(hints)[:3] == ["guild", "user", "warns"]
    assert _required(raw_type(Warn)) == frozenset({"guild", "user"})
    assert hints["kind"] == typing.Literal["warn", "note"]
    assert typing.get_args(hints["reasons"])[0] is raw_type(Reason)
    assert set(typing.get_type_hints(raw_type(Config))) == {"_id", "prefix"}
    assert "_v" in _optional(raw_type(Note))


def test_meta_names_and_totality() -> None:
    assert raw_name(Legacy) == "LegacyDict"
    assert _required(raw_type(Legacy)) == frozenset()
    assert "class LegacyDict(TypedDict, total=False):" in render_raw_module([Legacy])


def test_keys_that_are_not_identifiers_use_the_functional_form() -> None:
    source = render_raw_module([Odd])
    assert 'OddRaw = TypedDict(\n    "OddRaw",' in source
    namespace: dict[str, object] = {}
    exec(source, namespace)
    assert typing.get_type_hints(namespace["OddRaw"]) == {"class": str}


def test_generated_module_matches_the_runtime_types() -> None:
    for model in (Warn, Config, Note, Reason):
        generated = getattr(models_raw, raw_name(model))
        assert _required(generated) == _required(raw_type(model))
        assert list(typing.get_type_hints(generated)) == list(typing.get_type_hints(raw_type(model)))


def test_json_schema() -> None:
    schema = json_schema(Warn)
    assert schema["title"] == "WarnRaw"
    assert schema["required"] == ["guild", "user"]
    assert schema["properties"]["warns"] == {"type": "integer", "minimum": 0}
    assert schema["properties"]["reasons"] == {"type": "array", "items": {"$ref": "#/$defs/ReasonRaw"}}
    assert schema["$defs"]["ReasonRaw"]["properties"]["text"] == {"type": "string", "minLength": 1, "maxLength": 100}
    assert schema["properties"]["last"]["anyOf"][0] == {"type": "string", "format": "date-time", "x-bson": "date"}


def test_cli_check_catches_stale_files(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["raw", "tests.models", "-o", "tests/models_raw.py", "--check"]) == 0
    stale = tmp_path / "raw.py"
    stale.write_text("# old\n")
    assert main(["raw", "tests.models", "-o", str(stale), "--check"]) == 1
    assert "out of date" in capsys.readouterr().err
    assert main(["schema", "tests.models:Warn", "-o", str(tmp_path / "s.json")]) == 0
    assert '"WarnRaw"' in (tmp_path / "s.json").read_text()


def test_aggregation_pipelines() -> None:
    from bsonix import Count, Sum
    from tests.integration.test_mongo_05 import Pair, PerGuild

    pipeline = Warn.aggregate().match(Warn.guild == 1).group(PerGuild, by=Warn.guild, total=Sum(Warn.warns)).pipeline
    assert pipeline == [
        {"$match": {"guild": 1}},
        {"$group": {"_id": "$guild", "total": {"$sum": "$warns"}}},
        {"$project": {"total": 1, "guild": "$_id", "_id": 0}},
    ]
    pairs = Warn.aggregate().group(Pair, by={"guild": Warn.guild, "user": Warn.user}, count=Count()).pipeline
    assert pairs[-1] == {"$project": {"n": 1, "guild": "$_id.guild", "user": "$_id.user", "_id": 0}}
    with pytest.raises(TypeError, match=r"needs values for \['total'\]"):
        Warn.aggregate().group(PerGuild, by=Warn.guild)
    with pytest.raises(TypeError, match=r"has no fields \['nope'\]"):
        Warn.aggregate().group(PerGuild, by=Warn.guild, total=Count(), nope=Count())
    # Each step returns a new pipeline, so a base can be shared.
    base = Warn.aggregate().match(Warn.guild == 1)
    assert len(base.limit(1).pipeline) == 2 and len(base.pipeline) == 1


def test_cli_takes_packages_with_reexports(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["raw", "tests.pkg"]) == 0
    out = capsys.readouterr().out
    # `Own` lives in a submodule; `Warn` is only imported from elsewhere.
    assert "class OwnRaw" in out and "WarnRaw" not in out
