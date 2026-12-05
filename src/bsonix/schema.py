from __future__ import annotations

import datetime
import enum
import types
import typing
from typing import Any, Literal, get_args, get_origin

from bson import ObjectId

from .constraints import Ge, Gt, Le, Len, Lt, Regex
from .json import JsonValue
from .model import Model
from .raw import raw_fields, raw_name

# JSON Schema (Draft 2020-12) of a model's stored shape. Conventions match the AutoMod contracts codegen: dates are
# `date-time` strings, ObjectIds strings, and `x-bson` names the BSON type a driver hands back.

type JsonSchema = dict[str, Any]

DRAFT = "https://json-schema.org/draft/2020-12/schema"


def json_schema(model: type[Model]) -> JsonSchema:
    """The model as one schema document: the model at the top, embedded models under `$defs`."""
    defs: dict[str, JsonSchema] = {}
    root = _object(model, defs)
    document: JsonSchema = {"$schema": DRAFT, "title": raw_name(model), **root}
    defs.pop(raw_name(model), None)
    if defs:
        document["$defs"] = {name: defs[name] for name in sorted(defs)}
    return document


def _object(model: type[Model], defs: dict[str, JsonSchema]) -> JsonSchema:
    name = raw_name(model)
    # Registered before the fields, so a model that contains itself becomes a `$ref`.
    defs[name] = {}
    properties: dict[str, JsonSchema] = {}
    required: list[str] = []
    for key, tp, is_required in raw_fields(model):
        properties[key] = _schema(tp, defs)
        if is_required:
            required.append(key)
    node: JsonSchema = {"type": "object", "properties": properties}
    if required:
        node["required"] = required
    defs[name] = node
    return node


def _schema(tp: object, defs: dict[str, JsonSchema]) -> JsonSchema:
    origin = get_origin(tp)
    args = get_args(tp)
    if origin is typing.Annotated:
        node = _schema(args[0], defs)
        for meta in args[1:]:
            node |= _constraint(meta, node)
        return node
    if tp is None or tp is types.NoneType:
        return {"type": "null"}
    if tp is Any or tp is object:
        return {}
    simple = _SIMPLE.get(tp)
    if simple is not None:
        return dict(simple)
    if isinstance(tp, type) and issubclass(tp, enum.Enum):
        return {"enum": [member.value for member in tp]}
    if isinstance(tp, type) and issubclass(tp, Model):
        if raw_name(tp) not in defs:
            _object(tp, defs)
        return {"$ref": f"#/$defs/{raw_name(tp)}"}
    if origin is Literal:
        return {"enum": list(args)}
    if origin in (typing.Union, types.UnionType):
        return {"anyOf": [_schema(arg, defs) for arg in args]}
    if origin in (list, set, frozenset) or tp in (list, set, frozenset):
        return {"type": "array", "items": _schema(args[0], defs) if args else {}}
    if origin is tuple:
        if len(args) == 2 and args[1] is Ellipsis:
            return {"type": "array", "items": _schema(args[0], defs)}
        return {
            "type": "array",
            "prefixItems": [_schema(arg, defs) for arg in args],
            "minItems": len(args),
            "maxItems": len(args),
        }
    if origin is dict or tp is dict:
        return {"type": "object", "additionalProperties": _schema(args[1], defs) if len(args) == 2 else {}}
    if tp is JsonValue:
        return {}
    if isinstance(tp, typing.TypeAliasType):
        return _schema(tp.__value__, defs)
    raise TypeError(f"bsonix: no JSON Schema form for {tp!r}")


_SIMPLE: dict[object, JsonSchema] = {
    str: {"type": "string"},
    bool: {"type": "boolean"},
    int: {"type": "integer"},
    float: {"type": "number"},
    bytes: {"type": "string", "contentEncoding": "base64", "x-bson": "binary"},
    datetime.datetime: {"type": "string", "format": "date-time", "x-bson": "date"},
    ObjectId: {"type": "string", "x-bson": "objectId"},
}


def _constraint(meta: object, node: JsonSchema) -> JsonSchema:
    kind = node.get("type")
    if isinstance(meta, Ge):
        return {"minimum": meta.bound}
    if isinstance(meta, Gt):
        return {"exclusiveMinimum": meta.bound}
    if isinstance(meta, Le):
        return {"maximum": meta.bound}
    if isinstance(meta, Lt):
        return {"exclusiveMaximum": meta.bound}
    if isinstance(meta, Len):
        low, high = ("minLength", "maxLength") if kind == "string" else ("minItems", "maxItems")
        if kind == "object":
            low, high = "minProperties", "maxProperties"
        out: JsonSchema = {low: meta.min} if meta.min else {}
        if meta.max is not None:
            out[high] = meta.max
        return out
    if isinstance(meta, Regex):
        return {"pattern": meta.pattern}
    return {}
