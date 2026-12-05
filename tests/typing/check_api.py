# Checked by basedpyright and mypy, never run. `assert_type` pins inferred types; each ignore marks a line that
# must stay an error, and `reportUnnecessaryTypeIgnoreComment` / `warn_unused_ignores` fail if it stops being one.
from __future__ import annotations

from typing import assert_type

from bsonix import Expr, Filter, FindQuery, Sort
from tests.models import Config, Reason, Warn


async def check() -> None:
    w = Warn(guild=1, user=2)
    assert_type(w.guild, int)
    assert_type(w.reasons, list[Reason])
    assert_type(w.top, Reason | None)
    assert_type(Warn.guild, Expr[int, Warn])
    assert_type(Warn.guild == 1, Filter[Warn])
    assert_type((Warn.guild == 1) & (Warn.warns > 2), Filter[Warn])
    assert_type(-Warn.warns, Sort[Warn])
    assert_type(Warn.find(Warn.guild == 1), FindQuery[Warn])
    assert_type(await Warn.find(Warn.guild == 1).sort(-Warn.warns).to_list(), list[Warn])
    assert_type(await Warn.find_one(Warn.user.in_([1, 2])), Warn | None)
    assert_type(await Warn.get(1), Warn)
    assert_type(await w.insert(), Warn)
    assert_type(await Config(id="g").save(), Config)

    w.warns = 3
    w.warns = "3"  # type: ignore[assignment]  # pyright: ignore[reportAttributeAccessIssue]
    Warn(guild="1", user=2)  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
    Warn(user=2)  # type: ignore[call-arg]  # pyright: ignore[reportCallIssue]
    await Warn.find(Config.id == "g").to_list()  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
    await Warn.find(Warn.guild == "1").to_list()  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
    Warn.user.in_(["a"])  # type: ignore[list-item]  # pyright: ignore[reportArgumentType]
