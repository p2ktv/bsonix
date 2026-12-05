from __future__ import annotations

import enum
from typing import Any, cast

import pytest

from bsonix import Document, Field, ValidationError, field


class Color(enum.StrEnum):
    RED = "red"


class Sample(Document):
    amount: Field[int]
    ratio: Field[float] = field(default=1.0)
    tags: Field[list[str]] = field(default_factory=list)
    note: Field[str | None] = field(default=None)
    colors: Field[list[Color]] = field(default_factory=list)


def test_inline_checks_accept_and_normalize() -> None:
    s = Sample(amount=1, ratio=2, tags=["a"], note=None, colors=[Color.RED])
    assert s.to_raw() == {"amount": 1, "ratio": 2.0, "tags": ["a"], "note": None, "colors": ["red"]}
    assert isinstance(s.to_raw()["ratio"], float)


def test_lists_are_copied() -> None:
    tags = ["a"]
    s = Sample(amount=1, tags=tags)
    tags.append("b")
    assert s.tags == ["a"]


def test_fallbacks_report_the_same_errors() -> None:
    with pytest.raises(ValidationError) as info:
        Sample(amount=cast("Any", True), ratio=cast("Any", "x"), tags=cast("Any", ["a", 1]), note=cast("Any", 3))
    assert sorted(path for path, _ in info.value.errors) == ["amount", "note", "ratio", "tags[1]"]


def test_missing_and_unknown_fields() -> None:
    with pytest.raises(TypeError, match="missing field 'amount'"):
        cast("Any", Sample)()
    with pytest.raises(TypeError, match=r"unknown fields \['nope'\]"):
        cast("Any", Sample)(amount=1, nope=2)


def test_fields_cannot_take_method_or_private_names() -> None:
    with pytest.raises(TypeError, match=r"Bad.count: the name is taken by Document"):

        class Bad(Document):  # pyright: ignore[reportUnusedClass]
            count: Field[int]  # pyright: ignore[reportIncompatibleMethodOverride]  # type: ignore[assignment]

    with pytest.raises(TypeError, match="taken by bsonix"):

        class Private(Document):  # pyright: ignore[reportUnusedClass]
            _data2: Field[int]
