# Checked by basedpyright and mypy, never run. `assert_type` pins inferred types; each ignore marks a line that
# must stay an error, and `reportUnnecessaryTypeIgnoreComment` / `warn_unused_ignores` fail if it stops being one.
from __future__ import annotations

from typing import Any, assert_type

from bsonix import (
    Aggregation,
    Avg,
    Bulk,
    BulkResult,
    Change,
    ChangeStream,
    Document,
    Expr,
    Field,
    Filter,
    FindQuery,
    Push,
    Sort,
    Sum,
    Update,
    run_in_transaction,
    transaction,
)
from tests.integration.test_mongo_05 import PerGuild
from tests.integration.test_polymorphic import Call, Note, Record
from tests.models import Config, Reason, Warn
from tests.models_raw import ReasonRaw, WarnRaw


class Pinned(Document, collection="pinned"):
    reason: Field[Reason]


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
    assert_type(Warn.warns.inc(1), Update[Warn])
    assert_type(Warn.reasons.push(Reason(mod=1, text="x")), Update[Warn])
    assert_type(await Warn.update_many(Warn.guild == 1, Warn.warns.inc(1), Warn.state.set("closed")), int)
    assert_type(await Warn.find_one_and_update(Warn.guild == 1, Warn.last.max(None)), Warn | None)
    assert_type(await w.update(Warn.reasons.pull(Reason(mod=1, text="x"))), Warn)

    assert_type(Warn.watch(Warn.guild == 1, operations=["insert"]), ChangeStream[Warn])
    async for change in Warn.watch():
        assert_type(change, Change[Warn])
        assert_type(change.document, Warn | None)
    async with transaction():
        await w.save()

    async def total() -> int:
        return await Warn.count()

    assert_type(await run_in_transaction(total), int)

    assert_type(Warn.top.at(Reason.text), Expr[str, Warn])
    assert_type(Warn.top.at(Reason.text) == "x", Filter[Warn])
    assert_type(Warn.top.at(Reason.text).set("x"), Update[Warn])

    assert_type(Pinned.reason.at(Reason.mod), Expr[int, Pinned])
    assert_type(Pinned.reason.at(Reason.text).set("x"), Update[Pinned])
    assert_type(Warn.reasons.any(Reason.mod == 1, Reason.text.startswith("a")), Filter[Warn])

    assert_type(Warn.find().select(Warn.user), FindQuery[Warn])
    async with Warn.bulk() as bulk:
        assert_type(bulk, Bulk[Warn])
        bulk.insert(w).update_many(Warn.guild == 1, Warn.warns.inc(1))
    assert_type(await Warn.bulk().execute(), BulkResult)

    w.warns = 3
    w.warns = "3"  # type: ignore[assignment]  # pyright: ignore[reportAttributeAccessIssue]
    Warn(guild="1", user=2)  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
    Warn(user=2)  # type: ignore[call-arg]  # pyright: ignore[reportCallIssue]
    await Warn.find(Config.id == "g").to_list()  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
    await Warn.find(Warn.guild == "1").to_list()  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
    Warn.user.in_(["a"])  # type: ignore[list-item]  # pyright: ignore[reportArgumentType]
    Warn.state.inc(1)  # type: ignore[arg-type]  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]
    Warn.warns.set("3")  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
    Warn.reasons.push(1)  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
    Warn.guild.push(1)  # type: ignore[misc, arg-type]  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]
    await Warn.update_many(Warn.guild == 1, Config.prefix.set("x"))  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
    Warn.watch(operations=["drop"])  # type: ignore[list-item]  # pyright: ignore[reportArgumentType]
    Warn.watch(Config.id == "g")  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
    Warn.top.at(Warn.guild)  # type: ignore[arg-type]  # pyright: ignore[reportCallIssue, reportArgumentType]
    Warn.reasons.any(Warn.guild == 1)  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
    Warn.guild.any(Reason.mod == 1)  # type: ignore[misc]  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]
    Warn.find(Warn.top.at(Reason.text) == 1)  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
    Warn.bulk().insert(Config(id="g"))  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
    Warn.find().select(Config.prefix)  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]


async def check_05() -> None:
    stats = Warn.aggregate().match(Warn.guild == 1).group(PerGuild, by=Warn.guild, total=Sum(Warn.warns))
    assert_type(stats, Aggregation[PerGuild])
    assert_type(await stats.match(PerGuild.total > 3).sort(-PerGuild.total).to_list(), list[PerGuild])
    assert_type(await stats.first(), PerGuild | None)
    assert_type(Sum(Warn.warns), Sum[int])
    assert_type(Avg(Warn.warns), Avg)
    assert_type(Push(Warn.reasons.each(Reason.text)), Push[str])
    assert_type(Warn.reasons.each(Reason.mod), Expr[int, Warn])
    assert_type(await Warn.find().raw(), list[dict[str, Any]])
    assert_type(await Warn.find().raw(WarnRaw), list[WarnRaw])
    raw = (await Warn.find().raw(WarnRaw))[0]
    assert_type(raw["guild"], int)
    assert_type(raw.get("reasons"), list[ReasonRaw] | None)

    stats.match(Warn.guild == 1)  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
    Warn.aggregate().match(PerGuild.total > 3)  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
    Sum(Warn.state)  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
    Warn.guild.each(Reason.mod)  # type: ignore[misc, arg-type]  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]
    Warn.aggregate().unwind(Warn.guild)  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
    raw["nope"]  # type: ignore[typeddict-item]  # pyright: ignore[reportGeneralTypeIssues]
    raw["warns"]  # pyright: ignore[reportTypedDictNotRequiredAccess]

    # Polymorphic collections: the base reads as the base type, each variant as itself and keeps the base's fields.
    assert_type(await Record.find().to_list(), list[Record])
    assert_type(await Note.find(Note.session == "s").to_list(), list[Note])
    assert_type(Call.seq, Expr[int, Call])
    assert_type(await Call.update_one(Call.seq == 1, Call.ms.set(1)), bool)
    Note.find(Call.seq == 1)  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]

    # Positional updates and projections.
    assert_type(Warn.reasons.matched(Reason.text), Expr[str, Warn])
    assert_type(Warn.reasons.first_match(), Expr[list[Reason], Warn])
    Warn.guild.matched(Reason.text)  # type: ignore[misc, arg-type]  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]
