from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, Literal, cast, final

from .codec import encode
from .errors import ValidationError

if TYPE_CHECKING:
    from .expr import Query
    from .model import Model

type UpdateOp = Literal["$set", "$unset", "$inc", "$min", "$max", "$push", "$addToSet", "$pull"]


@final
class Update[M: "Model"]:
    """One change for `update_one`, `update_many` and `Document.update`, as `Model.field.inc(1)` builds it."""

    __slots__ = ("key", "op", "value")

    def __init__(self, op: UpdateOp, key: str, value: object) -> None:
        self.op: UpdateOp = op
        self.key = key
        self.value = value

    def __repr__(self) -> str:
        return f"Update({self.op!r}, {self.key!r}, {self.value!r})"


def compile_updates(model: type[Model], updates: Iterable[Update[Any]]) -> Query:
    """Check the values against the fields and merge the changes into one update document.

    `set`, `min` and `max` values go through the field's type, constraints and validators. `push` and `add_to_set`
    items are checked against the item type. `inc` only checks that the amount is a number: constraints such as
    `Ge(0)` can't see the result, which only exists on the server.
    """
    model.__bsonix_resolve__()
    by_key = model.__bsonix_by_key__
    out: dict[str, dict[str, object]] = {}
    errors: list[tuple[str, str]] = []
    for update in updates:
        attr = by_key[update.key]
        if any(update.key in fields for fields in out.values()):
            raise ValueError(f"{model.__name__}.{attr} is changed twice in one update")
        out.setdefault(update.op, {})[update.key] = _value(model, attr, update, errors)
    if errors:
        raise ValidationError(model.__name__, errors)
    if not out:
        raise ValueError("an update needs at least one change, such as Model.field.set(value)")
    return dict(out)


def _value(model: type[Model], attr: str, update: Update[Any], errors: list[tuple[str, str]]) -> object:
    match update.op:
        case "$set" | "$min" | "$max":
            return model.__bsonix_check_field__(attr, update.value, attr, errors)
        case "$unset":
            if not model.__bsonix_fields__[attr].info.has_default:
                errors.append((attr, "field required, can't be unset"))
            return ""
        case "$inc":
            if isinstance(update.value, bool) or not isinstance(update.value, int | float):
                errors.append((attr, f"expected a number, got {type(update.value).__name__}"))
            return update.value
        case "$push" | "$addToSet":
            items = model.__bsonix_checkers__[attr](list(_items(update)), attr, errors)
            return {"$each": items}
        case "$pull":
            return {"$in": [encode(item) for item in _items(update)]}


def _items(update: Update[Any]) -> tuple[object, ...]:
    value = update.value
    return cast("tuple[object, ...]", value) if isinstance(value, tuple) else (value,)
