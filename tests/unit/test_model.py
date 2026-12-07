from __future__ import annotations

import pytest

from bsonix import EmbeddedDocument, Field, MissingFieldError, ValidationError, field
from tests.models import Config, Kind, Reason, Warn


def test_defaults_and_encoding() -> None:
    w = Warn(guild=1, user=2, kind=Kind.NOTE, reasons=[Reason(mod=3, text="spam")])
    assert w.to_raw() == {
        "guild": 1,
        "user": 2,
        "warns": 0,
        "kind": "note",
        "state": "open",
        "last": None,
        "reasons": [{"mod": 3, "text": "spam"}],
        "top": None,
        "saved": 0,
    }


def test_reads_wrap_embedded_models() -> None:
    w = Warn(guild=1, user=2, reasons=[Reason(mod=3, text="spam")], top=Reason(mod=4, text="x"))
    assert isinstance(w.reasons[0], Reason)
    assert w.reasons[0].text == "spam"
    assert w.top is not None and w.top.mod == 4


def test_embedded_changes_write_through() -> None:
    w = Warn(guild=1, user=2, top=Reason(mod=4, text="x"))
    assert w.top is not None
    w.top.text = "changed"
    assert w.to_raw()["top"] == {"mod": 4, "text": "changed"}


def test_missing_and_unknown_fields() -> None:
    with pytest.raises(TypeError, match="missing field 'user'"):
        Warn(guild=1)  # pyright: ignore[reportCallIssue]
    with pytest.raises(TypeError, match="unknown fields"):
        Warn(guild=1, user=2, nope=3)  # pyright: ignore[reportCallIssue]


def test_validation_collects_every_error() -> None:
    with pytest.raises(ValidationError) as info:
        Warn(guild="x", user=2, warns=-1, state="maybe", reasons=[Reason.from_raw({"mod": 1, "text": ""})])  # pyright: ignore[reportArgumentType]
    assert info.value.errors == [
        ("guild", "expected an integer, got str"),
        ("warns", "must be >= 0"),
        ("state", "expected one of ['open', 'closed'], got 'maybe'"),
        ("reasons[0].text", "must be at least 1 characters"),
    ]


def test_bool_is_not_an_int() -> None:
    with pytest.raises(ValidationError):
        Warn(guild=True, user=2)


def test_validator_transforms_value() -> None:
    assert Warn(guild=1, user=2, warns=500).warns == 100


def test_from_raw_trusts_the_document() -> None:
    w = Warn.from_raw({"guild": "not validated", "user": 2})
    assert w.guild == "not validated"
    assert w.warns == 0
    assert w.to_raw()["warns"] == 0


def test_missing_field_without_default() -> None:
    with pytest.raises(MissingFieldError):
        _ = Warn.from_raw({"guild": 1}).user


def test_typo_assignment_is_rejected() -> None:
    w = Warn(guild=1, user=2)
    with pytest.raises(AttributeError):
        w.gild = 3  # type: ignore[attr-defined]  # pyright: ignore[reportAttributeAccessIssue]


def test_key_maps_to_stored_name() -> None:
    assert Config(id="g1").to_raw() == {"_id": "g1", "prefix": "!"}
    assert (Config.id == "g1").query == {"_id": "g1"}


def test_equality_and_repr() -> None:
    assert Warn(guild=1, user=2) == Warn(guild=1, user=2)
    assert Warn(guild=1, user=2) != Warn(guild=1, user=3)
    assert repr(Config(id="g")) == "Config(id='g', prefix='!')"


def test_embedded_lists_change_in_place() -> None:
    w = Warn(guild=1, user=2)
    w.reasons.append(Reason(mod=1, text="a"))
    w.reasons.extend([Reason(mod=2, text="b"), Reason(mod=3, text="c")])
    del w.reasons[0]
    w.reasons[0].text = "B"
    w.reasons.sort(key=lambda r: -r.mod)
    assert w.to_raw()["reasons"] == [{"mod": 3, "text": "c"}, {"mod": 2, "text": "B"}]
    assert w.reasons == [Reason(mod=3, text="c"), Reason(mod=2, text="B")]


class Board(EmbeddedDocument):
    by_user: Field[dict[str, Reason]] = field(default_factory=dict)


def test_embedded_dicts_change_in_place() -> None:
    board = Board.from_raw({"by_user": {"a": {"mod": 1, "text": "a"}}})
    assert isinstance(board.by_user["a"], Reason)
    board.by_user["a"].text = "A"
    board.by_user["b"] = Reason(mod=2, text="b")
    board.by_user.update(c=Reason(mod=3, text="c"))
    board.by_user.setdefault("d", Reason(mod=4, text="d"))
    del board.by_user["c"]
    assert board.by_user.pop("d") == Reason(mod=4, text="d")
    assert board.to_raw()["by_user"] == {"a": {"mod": 1, "text": "A"}, "b": {"mod": 2, "text": "b"}}
    board.by_user.clear()
    assert board.to_raw()["by_user"] == {}
