from __future__ import annotations

import datetime
import types
import typing
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, cast, get_args, get_origin

from bson import ObjectId

from .codec import PLAIN, encode
from .fields import MISSING

if TYPE_CHECKING:
    from .model import Model

# Per model, `Model.__init__` and the full check are generated as straight-line code (like `dataclasses` does),
# with the common type checks inlined; anything unusual falls back to the field's checker, which reports errors.

type InitFn = Callable[[dict[str, Any]], dict[str, Any]]
type CheckFn = Callable[[dict[str, Any], str, list[tuple[str, str]]], None]

_INLINE: dict[object, str] = {
    int: "int",
    str: "str",
    float: "float",
    bool: "bool",
    datetime.datetime: "datetime",
    ObjectId: "ObjectId",
}


def _fast_test(tp: object) -> str | None:
    """A Python expression on `v` that is true when the value certainly passes; None when only the checker knows."""
    if tp in _INLINE:
        return f"v.__class__ is {_INLINE[tp]}"
    item = _plain_item(tp)
    if item is not None:
        return f"v.__class__ is list and all(x.__class__ is {_INLINE[item]} for x in v)"
    if get_origin(tp) in (typing.Union, types.UnionType):
        parts = [_fast_test(arg) if arg is not type(None) else "v is None" for arg in get_args(tp)]
        if all(part is not None for part in parts):
            return " or ".join(f"({part})" for part in parts)
    return None


def _plain_item(tp: object) -> object | None:
    """The item type of `list[int]`, `list[str]` and the like; None for anything else."""
    if get_origin(tp) is list:
        args: tuple[object, ...] = get_args(tp)
        if len(args) == 1 and args[0] in _INLINE:
            return args[0]
    return None


def compile_init(cls: type[Model], name_types: dict[str, object]) -> InitFn:
    lines = ["def init(values):", "    data = {}"]
    env: dict[str, Any] = {"MISSING": MISSING, "PLAIN": PLAIN, "encode": encode, "names": frozenset(name_types)}
    for index, (attr, f) in enumerate(cls.__bsonix_fields__.items()):
        key = repr(f.key)
        lines.append(f"    v = values.get({attr!r}, MISSING)")
        lines.append("    if v is MISSING:")
        if f.info.default_factory is not None:
            env[f"factory_{index}"] = f.info.default_factory
            lines.append(f"        v = factory_{index}()")
        elif f.info.has_default:
            env[f"default_{index}"] = f.info.default
            lines.append(f"        v = default_{index}")
        else:
            lines.append(f"        raise TypeError({f'{cls.__name__}() missing field {attr!r}'!r})")
        if f.info.omit_none:
            lines.append("    if v is not None:")
            lines.append(f"        data[{key}] = v if v.__class__ in PLAIN else encode(v)")
            continue
        if _plain_item(name_types[attr]) is not None:
            # A copy, as `encode` would make; the check that follows looks at the items.
            lines.append(
                f"    data[{key}] = v[:] if v.__class__ is list and all(x.__class__ in PLAIN for x in v) else encode(v)"
            )
        else:
            lines.append(f"    data[{key}] = v if v.__class__ in PLAIN else encode(v)")
    lines.append("    if not values.keys() <= names:")
    lines.append(
        f"        raise TypeError({cls.__name__ + '() got unknown fields '!r} + repr(sorted(set(values) - names)))"
    )
    lines.append("    return data")
    return cast("InitFn", _build(lines, env, "init"))


def compile_check(cls: type[Model], name_types: dict[str, object]) -> CheckFn:
    env: dict[str, Any] = {"int": int, "str": str, "float": float, "bool": bool}
    env |= {"datetime": datetime.datetime, "ObjectId": ObjectId, "encode": encode}
    lines = ["def check(data, prefix, errors):"]
    for index, (attr, key, has_default, checker, validators) in enumerate(cls.__bsonix_plan__):
        env[f"checker_{index}"] = checker
        env[f"validators_{index}"] = validators
        test = None if validators else _fast_test(name_types[attr])
        k = repr(key)
        lines.append(f"    if {k} in data:")
        lines.append(f"        v = data[{k}]")
        indent = "        "
        if test is not None:
            lines.append(f"        if not ({test}):")
            indent = "            "
        lines.append(f"{indent}before = len(errors)")
        lines.append(f"{indent}r = checker_{index}(v, prefix + {attr!r}, errors)")
        if validators:
            lines.append(f"{indent}if len(errors) == before:")
            lines.append(f"{indent}    for validate in validators_{index}:")
            lines.append(f"{indent}        try:")
            lines.append(f"{indent}            r = encode(validate(r))")
            lines.append(f"{indent}        except ValueError as exc:")
            lines.append(f"{indent}            errors.append((prefix + {attr!r}, str(exc)))")
        lines.append(f"{indent}if r is not v:")
        lines.append(f"{indent}    data[{k}] = r")
        if not has_default:
            lines.append("    else:")
            lines.append(f"        errors.append((prefix + {attr!r}, 'field required'))")
    lines.append("    return None")
    return cast("CheckFn", _build(lines, env, "check"))


def _build(lines: list[str], env: dict[str, Any], name: str) -> Any:  # noqa: ANN401
    namespace: dict[str, Any] = {}
    exec("\n".join(lines), env, namespace)
    return namespace[name]
