from __future__ import annotations

from bsonix import Filter
from bsonix.expr import compile_filters
from tests.models import Reason, Warn


def test_comparisons() -> None:
    assert (Warn.guild == 1).query == {"guild": 1}
    assert (Warn.guild != 1).query == {"guild": {"$ne": 1}}
    assert (Warn.warns > 1).query == {"warns": {"$gt": 1}}
    assert (Warn.warns >= 1).query == {"warns": {"$gte": 1}}
    assert (Warn.warns < 1).query == {"warns": {"$lt": 1}}
    assert (Warn.warns <= 1).query == {"warns": {"$lte": 1}}


def test_equality_with_a_document_uses_eq() -> None:
    assert (Warn.top == Reason(mod=1, text="a")).query == {"top": {"$eq": {"mod": 1, "text": "a"}}}


def test_boolean_operators_flatten() -> None:
    f = (Warn.guild == 1) & (Warn.user == 2) & (Warn.warns > 0)
    assert f.query == {"$and": [{"guild": 1}, {"user": 2}, {"warns": {"$gt": 0}}]}
    assert ((Warn.guild == 1) | (Warn.guild == 2)).query == {"$or": [{"guild": 1}, {"guild": 2}]}
    assert (~(Warn.guild == 1)).query == {"$nor": [{"guild": 1}]}


def test_helpers() -> None:
    assert Warn.user.in_([1, 2]).query == {"user": {"$in": [1, 2]}}
    assert Warn.user.not_in([1]).query == {"user": {"$nin": [1]}}
    assert Warn.last.is_null().query == {"last": None}
    assert Warn.last.exists(False).query == {"last": {"$exists": False}}
    assert Warn.state.matches("^op", ignore_case=True).query == {"state": {"$regex": "^op", "$options": "i"}}
    assert Warn.state.startswith("a.b").query == {"state": {"$regex": "^a\\.b"}}


def test_sort_keys() -> None:
    assert ((-Warn.warns).key, (-Warn.warns).direction) == ("warns", -1)
    assert Warn.warns.asc().direction == 1


def test_compile_filters() -> None:
    assert compile_filters([]) == {}
    assert compile_filters([Warn.guild == 1]) == {"guild": 1}
    assert compile_filters([Warn.guild == 1, Filter.raw({"x": 1})]) == {"$and": [{"guild": 1}, {"x": 1}]}
