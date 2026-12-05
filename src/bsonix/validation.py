from __future__ import annotations

import datetime
import enum
import types
import typing
from collections.abc import Callable, Mapping, MutableMapping, MutableSequence, Sequence
from typing import TYPE_CHECKING, Any, Literal, cast, get_args, get_origin

from bson import ObjectId

from .constraints import Constraint

if TYPE_CHECKING:
    from .model import Model

# Checks a value at `path`, appends problems to `errors` and returns the value as it will be stored.
type Checker = Callable[[object, str, list[tuple[str, str]]], object]

_SEQUENCES: tuple[object, ...] = (list, tuple, set, frozenset, Sequence, MutableSequence)
_MAPPINGS: tuple[object, ...] = (dict, Mapping, MutableMapping)
_FAILED: Any = object()


def compile_checker(tp: object) -> Checker:
    """Build the checker of a type once; models call it on every write."""
    origin = get_origin(tp)
    args = get_args(tp)

    if origin is typing.Annotated:
        inner = compile_checker(args[0])
        constraints = [meta for meta in args[1:] if callable(getattr(meta, "check", None))]
        return _with_constraints(inner, cast("list[Constraint]", constraints))
    if tp is Any or tp is object:
        return _passthrough
    if tp is None or tp is types.NoneType:
        return _instance(types.NoneType, "None")
    if tp is bool:
        return _instance(bool, "a boolean")
    if tp is int:
        return _int
    if tp is float:
        return _float
    if tp is datetime.datetime:
        return _instance(datetime.datetime, "a datetime")
    if isinstance(tp, type) and issubclass(tp, enum.Enum):
        return _enum(tp)
    if isinstance(tp, type) and hasattr(tp, "__bsonix_fields__"):
        return _model(cast("type[Model]", tp))
    if origin is Literal:
        return _literal(args)
    if origin in (typing.Union, types.UnionType):
        return _union([compile_checker(arg) for arg in args], tp)
    if origin in _SEQUENCES or tp in _SEQUENCES:
        return _sequence(compile_checker(args[0]) if args else _passthrough)
    if origin in _MAPPINGS or tp in _MAPPINGS:
        return _mapping(compile_checker(args[1]) if len(args) == 2 else _passthrough)
    if tp is ObjectId:
        return _instance(ObjectId, "an ObjectId")
    if isinstance(tp, type):
        return _instance(tp, f"a {tp.__name__}")
    return _passthrough


def _passthrough(value: object, path: str, errors: list[tuple[str, str]]) -> object:
    return value


def _instance(kind: type, label: str) -> Checker:
    def check(value: object, path: str, errors: list[tuple[str, str]]) -> object:
        if not isinstance(value, kind):
            errors.append((path, f"expected {label}, got {type(value).__name__}"))
        return value

    return check


def _int(value: object, path: str, errors: list[tuple[str, str]]) -> object:
    if isinstance(value, bool) or not isinstance(value, int):
        errors.append((path, f"expected an integer, got {type(value).__name__}"))
    return value


def _float(value: object, path: str, errors: list[tuple[str, str]]) -> object:
    if isinstance(value, bool) or not isinstance(value, int | float):
        errors.append((path, f"expected a number, got {type(value).__name__}"))
        return value
    return float(value)


def _enum(kind: type[enum.Enum]) -> Checker:
    def check(value: object, path: str, errors: list[tuple[str, str]]) -> object:
        if isinstance(value, kind):
            return value.value
        try:
            return kind(value).value
        except ValueError:
            errors.append((path, f"expected one of {[member.value for member in kind]}, got {value!r}"))
            return value

    return check


def _literal(allowed: tuple[object, ...]) -> Checker:
    def check(value: object, path: str, errors: list[tuple[str, str]]) -> object:
        # `True == 1`, so a literal match also compares types.
        if not any(value == option and type(value) is type(option) for option in allowed):
            errors.append((path, f"expected one of {list(allowed)!r}, got {value!r}"))
        return value

    return check


def _union(options: list[Checker], tp: object) -> Checker:
    def check(value: object, path: str, errors: list[tuple[str, str]]) -> object:
        for option in options:
            attempt: list[tuple[str, str]] = []
            result = option(value, path, attempt)
            if not attempt:
                return result
        errors.append((path, f"expected {_type_name(tp)}, got {type(value).__name__}"))
        return value

    return check


def _sequence(item: Checker) -> Checker:
    def check(value: object, path: str, errors: list[tuple[str, str]]) -> object:
        if not isinstance(value, list | tuple | set | frozenset):
            errors.append((path, f"expected a list, got {type(value).__name__}"))
            return value
        items = cast("list[object]", list(value))  # pyright: ignore[reportUnknownArgumentType]
        return [item(element, f"{path}[{index}]", errors) for index, element in enumerate(items)]

    return check


def _mapping(item: Checker) -> Checker:
    def check(value: object, path: str, errors: list[tuple[str, str]]) -> object:
        if not isinstance(value, Mapping):
            errors.append((path, f"expected a mapping, got {type(value).__name__}"))
            return value
        entries = cast("Mapping[object, object]", value)
        out: dict[str, object] = {}
        for key, element in entries.items():
            if not isinstance(key, str):
                errors.append((path, f"keys must be strings, got {type(key).__name__}"))
                continue
            out[key] = item(element, f"{path}.{key}", errors)
        return out

    return check


def _model(kind: type[Model]) -> Checker:
    def check(value: object, path: str, errors: list[tuple[str, str]]) -> object:
        data: object = value._data if isinstance(value, kind) else value
        if not isinstance(data, dict):
            errors.append((path, f"expected {kind.__name__}, got {type(value).__name__}"))
            return value
        return kind.__bsonix_check__(cast("dict[str, Any]", data), f"{path}.", errors)

    return check


def _with_constraints(inner: Checker, constraints: list[Constraint]) -> Checker:
    def check(value: object, path: str, errors: list[tuple[str, str]]) -> object:
        before = len(errors)
        result = inner(value, path, errors)
        if len(errors) == before:
            for constraint in constraints:
                if (message := constraint.check(result)) is not None:
                    errors.append((path, message))
        return result

    return check


def _type_name(tp: object) -> str:
    return getattr(tp, "__name__", None) or str(tp).replace("typing.", "")
