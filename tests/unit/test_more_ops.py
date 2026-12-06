from __future__ import annotations

import pytest

from bsonix import Update
from bsonix.update import compile_updates
from tests.models import Reason, Warn
from tests.unit.test_omit_none import Entry


def test_set_on_insert_and_push_options() -> None:
    assert compile_updates(
        Warn, [Warn.warns.set_on_insert(1), Warn.reasons.push(Reason(mod=1, text="a"), keep_last=5)]
    ) == {
        "$setOnInsert": {"warns": 1},
        "$push": {"reasons": {"$each": [{"mod": 1, "text": "a"}], "$slice": -5}},
    }
    assert compile_updates(Entry, [Entry.last.set_on_insert(None), Entry.note.set("x")]) == {"$set": {"note": "x"}}


def test_pull_where() -> None:
    assert compile_updates(Warn, [Warn.reasons.pull_where(Reason.mod == 1)]) == {"$pull": {"reasons": {"mod": 1}}}


def test_raw_updates_merge_and_conflict() -> None:
    merged = compile_updates(Warn, [Warn.warns.inc(1), Update.raw({"$set": {"top.text": "x"}, "$unset": {"last": ""}})])
    assert merged == {"$inc": {"warns": 1}, "$set": {"top.text": "x"}, "$unset": {"last": ""}}
    with pytest.raises(ValueError, match="twice"):
        compile_updates(Warn, [Warn.warns.inc(1), Update.raw({"$set": {"warns": 2}})])


def test_pipeline_stands_alone() -> None:
    stage = {"$set": {"warns": {"$add": [{"$ifNull": ["$warns", 0]}, 1]}}}
    assert Warn._update_parts(Warn.user == 1, [Update.pipeline(stage)], upsert=True) == ({"user": 1}, [stage])
    with pytest.raises(ValueError, match="combined"):
        Warn._update_parts(Warn.user == 1, [Update.pipeline(stage), Warn.warns.inc(1)], upsert=False)
    with pytest.raises(ValueError, match="stage"):
        Update.pipeline()
