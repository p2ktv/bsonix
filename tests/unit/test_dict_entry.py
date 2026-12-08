from __future__ import annotations

import pytest

from bsonix import Document, Field, ValidationError, field
from bsonix.update import compile_updates


class Day(Document, collection="days"):
    guild: Field[int]
    counts: Field[dict[str, int]] = field(default_factory=dict)
    names: Field[dict[str, str] | None] = field(default=None)
    nested: Field[dict[str, dict[str, int]]] = field(default_factory=dict)


def test_entry_filters_and_updates_one_key() -> None:
    assert (Day.counts.entry("42") > 3).query == {"counts.42": {"$gt": 3}}
    update = compile_updates(Day, [Day.counts.entry("42").inc(2), Day.counts.entry("7").set(1), Day.guild.set(1)])
    assert update == {"$inc": {"counts.42": 2}, "$set": {"counts.7": 1, "guild": 1}}
    assert compile_updates(Day, [Day.counts.entry("42").unset()]) == {"$unset": {"counts.42": ""}}


def test_entry_values_are_checked_against_the_value_type() -> None:
    with pytest.raises(ValidationError):
        compile_updates(Day, [Day.counts.entry("42").set("x")])  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
    with pytest.raises(ValidationError):
        compile_updates(Day, [Day.counts.entry("42").inc("x")])  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]


def test_entry_names_are_checked() -> None:
    for name in ("", "a.b", "$set"):
        with pytest.raises(ValueError, match="dict key"):
            Day.counts.entry(name)


def test_entry_and_whole_field_conflict() -> None:
    with pytest.raises(ValueError, match="twice"):
        compile_updates(Day, [Day.counts.entry("1").inc(1), Day.counts.set({})])


def test_nested_entries_set_and_check_the_inner_value_type() -> None:
    update = compile_updates(Day, [Day.nested.entry("a").entry("b").set(3)])
    assert update == {"$set": {"nested.a.b": 3}}
    with pytest.raises(ValidationError):
        compile_updates(Day, [Day.nested.entry("a").entry("b").set("x")])  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
