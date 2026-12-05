from __future__ import annotations

from typing import Any, cast

import pytest

from bsonix import MissingFieldError
from bsonix.descriptors import Guarded, PlainField
from tests.models import Config, Kind, Warn


def test_plain_fields_read_from_the_stored_dict() -> None:
    w = Warn.from_raw({"_id": 1, "guild": 1, "user": 2, "kind": "note"})
    assert (w.guild, w.kind) == (1, "note")
    assert isinstance(vars(Warn)["guild"], PlainField)
    # Lists, embedded documents and renamed keys keep the tracking descriptor.
    assert not isinstance(vars(Warn)["reasons"], PlainField)
    assert not isinstance(vars(Config)["id"], PlainField)
    assert vars(w) is w.to_raw()


def test_assignments_are_encoded_and_tracked() -> None:
    w = Warn.from_raw({"_id": 1, "guild": 1, "user": 2})
    w.kind = Kind.NOTE
    assert w.to_raw()["kind"] == "note"
    assert w._changed == {"kind"}
    with pytest.raises(AttributeError, match="no field 'gild'"):
        cast("Any", w).gild = 3


def test_missing_keys_fall_back_to_defaults_and_selection() -> None:
    w = Warn.from_raw({"_id": 1, "guild": 1, "user": 2})
    assert w.state == "open"
    partial = Warn.from_raw({"_id": 1, "user": 2}, selected=frozenset({"_id", "user"}))
    with pytest.raises(MissingFieldError, match="select"):
        _ = partial.guild


def test_stored_keys_cannot_shadow_methods() -> None:
    w = Warn.from_raw({"_id": 1, "guild": 1, "user": 2, "save": 1, "validate": "x", "_changed": 5})
    assert callable(w.save) and callable(w.validate)
    assert w._changed is None
    assert isinstance(vars(Warn)["_cap"], Guarded)
    with pytest.raises(AttributeError):
        cast("Any", w).save = 1
