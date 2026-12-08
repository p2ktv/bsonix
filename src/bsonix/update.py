from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any, Literal, cast, final

from .codec import encode
from .errors import ValidationError

# Marks an update target as one entry of a dict field (`Expr.entry`): "counts" + ENTRY.
ENTRY = "[]"

if TYPE_CHECKING:
    from .expr import Query
    from .model import Model

type UpdateOp = Literal[
    "$set",
    "$setOnInsert",
    "$unset",
    "$inc",
    "$min",
    "$max",
    "$push",
    "$addToSet",
    "$pull",
    "$pullWhere",
    "raw",
    "pipeline",
]


@final
class Update[M: "Model"]:
    """One change for `update_one`, `update_many` and `Document.update`, as `Model.field.inc(1)` builds it."""

    __slots__ = ("key", "op", "options", "target", "value")

    def __init__(
        self,
        op: UpdateOp,
        key: str,
        value: object,
        target: tuple[type[Model], str] | None,
        options: Mapping[str, object] | None = None,
    ) -> None:
        self.op: UpdateOp = op
        self.key = key
        self.value = value
        self.target = target
        # Modifiers next to `$each` (`$slice`) for `push`.
        self.options = options

    @staticmethod
    def pipeline(*stages: Mapping[str, Any]) -> Update[Any]:
        """An update pipeline (`[{"$set": {"total": {"$add": ["$a", "$b"]}}}]`), for values computed from the stored
        document in the same atomic write. It must be the only update of its write, and upserts add no defaults."""
        if not stages:
            raise ValueError("Update.pipeline() needs at least one stage")
        return Update("pipeline", "", [dict(stage) for stage in stages], None)

    @staticmethod
    def raw(document: Mapping[str, Mapping[str, Any]]) -> Update[Any]:
        """A hand-written update document (`{"$set": {"a.b": 1}}`), sent unchecked; the escape hatch for dynamic
        paths and operators bsonix doesn't model. It may be combined with other updates of other paths."""
        return Update("raw", "", {op: dict(fields) for op, fields in document.items()}, None)

    def __repr__(self) -> str:
        return f"Update({self.op!r}, {self.key!r}, {self.value!r})"


def compile_updates(model: type[Model], updates: Iterable[Update[Any]]) -> Query:
    """Check the values against the fields and merge the changes into one update document.

    `set`, `min` and `max` values go through the field's type, constraints and validators. `push` and `add_to_set`
    items are checked against the item type. `inc` only checks that the amount is a number: constraints such as
    `Ge(0)` can't see the result, which only exists on the server.
    """
    out: dict[str, dict[str, object]] = {}
    errors: list[tuple[str, str]] = []
    for update in updates:
        if update.op == "pipeline":
            raise ValueError("Update.pipeline() can't be combined with other updates")
        if update.op == "raw":
            for raw_op, fields in cast("dict[str, dict[str, object]]", update.value).items():
                for key, raw_value in fields.items():
                    if any(_overlaps(key, taken) for done in out.values() for taken in done):
                        raise ValueError(f"{model.__name__}.{key} is changed twice in one update")
                    out.setdefault(raw_op, {})[key] = raw_value
            continue
        if update.target is None:
            raise ValueError(f"{update.key} can't be updated: build updates from model fields")
        owner, attr = update.target
        # MongoDB rejects two changes to one path, or to a path and one inside it (`top` and `top.text`).
        if any(_overlaps(update.key, key) for fields in out.values() for key in fields):
            raise ValueError(f"{model.__name__}.{update.key} is changed twice in one update")
        owner.__bsonix_resolve__()
        if attr.endswith(ENTRY):
            field_attr = attr
            depth = 0
            while field_attr.endswith(ENTRY):
                field_attr, depth = field_attr.removesuffix(ENTRY), depth + 1
            value = _entry_value(owner, field_attr, depth, update, errors)
            out.setdefault(update.op, {})[update.key] = value
            continue
        value = _value(owner, attr, update, update.key, errors)
        op: str = "$pull" if update.op == "$pullWhere" else update.op
        if value is None and op in ("$set", "$setOnInsert") and owner.__bsonix_fields__[attr].info.omit_none:
            if op == "$setOnInsert":
                continue
            op, value = "$unset", ""
        out.setdefault(op, {})[update.key] = value
    if errors:
        raise ValidationError(model.__name__, errors)
    if not out:
        raise ValueError("an update needs at least one change, such as Model.field.set(value)")
    return dict(out)


def _overlaps(a: str, b: str) -> bool:
    return a == b or a.startswith(f"{b}.") or b.startswith(f"{a}.")


def _value(model: type[Model], attr: str, update: Update[Any], path: str, errors: list[tuple[str, str]]) -> object:
    match update.op:
        case "$set" | "$setOnInsert" | "$min" | "$max":
            return model.__bsonix_check_field__(attr, update.value, path, errors)
        case "$unset":
            if not model.__bsonix_fields__[attr].info.has_default:
                errors.append((path, "field required, can't be unset"))
            return ""
        case "$inc":
            if isinstance(update.value, bool) or not isinstance(update.value, int | float):
                errors.append((path, f"expected a number, got {type(update.value).__name__}"))
            return update.value
        case "$push" | "$addToSet":
            items = model.__bsonix_checkers__[attr](list(_items(update)), path, errors)
            return {"$each": items, **(update.options or {})}
        case "$pull":
            return {"$in": [encode(item) for item in _items(update)]}
        case "$pullWhere":
            return update.value
        case "raw" | "pipeline":
            return None


def _entry_value(
    model: type[Model], attr: str, depth: int, update: Update[Any], errors: list[tuple[str, str]]
) -> object:
    # The value is checked as the field holding only this entry (nested once per `entry()`), which applies the
    # dict's value type.
    match update.op:
        case "$set" | "$setOnInsert" | "$min" | "$max":
            names = update.key.split(".")[-depth:]
            wrapped: object = update.value
            for name in reversed(names):
                wrapped = {name: wrapped}
            checked: object = model.__bsonix_check_field__(attr, wrapped, update.key, errors)
            for name in names:
                if not isinstance(checked, dict):
                    return None
                checked = cast("dict[str, object]", checked)[name]
            return checked
        case "$unset":
            return ""
        case "$inc":
            return _value(model, attr, update, update.key, errors)
        case _:
            errors.append((update.key, f"{update.op} isn't supported on a dict entry"))
            return None


def _items(update: Update[Any]) -> tuple[object, ...]:
    value = update.value
    return cast("tuple[object, ...]", value) if isinstance(value, tuple) else (value,)
