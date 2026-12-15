"""Walk every sub-schema of a JSON Schema document."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

_MAP_KEYS = ("properties", "patternProperties", "$defs", "definitions", "dependentSchemas")
_LIST_KEYS = ("anyOf", "oneOf", "allOf", "prefixItems")
_SINGLE_KEYS = (
    "additionalProperties",
    "unevaluatedProperties",
    "propertyNames",
    "contains",
    "not",
    "if",
    "then",
    "else",
    "unevaluatedItems",
)


@dataclass
class Node:
    schema: object  # dict, or a bool schema
    path: str  # JSON-pointer-ish, e.g. "/properties/chat/items"
    depth: int  # object nesting depth (root object = 1)
    parent_key: str = ""  # keyword that led here ("properties", "items", ...)


def walk(schema: object, path: str = "", depth: int = 0, parent_key: str = "") -> Iterator[Node]:
    if isinstance(schema, dict) and _is_object(schema):
        depth += 1
    yield Node(schema, path, depth, parent_key)
    if not isinstance(schema, dict):
        return
    for key in _MAP_KEYS:
        sub = schema.get(key)
        if isinstance(sub, dict):
            for name, child in sub.items():
                yield from walk(child, f"{path}/{key}/{name}", depth, key)
    for key in _LIST_KEYS:
        sub = schema.get(key)
        if isinstance(sub, list):
            for i, child in enumerate(sub):
                yield from walk(child, f"{path}/{key}/{i}", depth, key)
    items = schema.get("items")
    if isinstance(items, dict | bool):
        yield from walk(items, f"{path}/items", depth, "items")
    elif isinstance(items, list):
        for i, child in enumerate(items):
            yield from walk(child, f"{path}/items/{i}", depth, "items")
    for key in _SINGLE_KEYS:
        sub = schema.get(key)
        if isinstance(sub, dict):
            yield from walk(sub, f"{path}/{key}", depth, key)


def _is_object(schema: dict) -> bool:
    t = schema.get("type")
    return t == "object" or (isinstance(t, list) and "object" in t) or (t is None and "properties" in schema)


def types_of(schema: dict) -> list[str]:
    t = schema.get("type")
    if isinstance(t, str):
        return [t]
    if isinstance(t, list):
        return [x for x in t if isinstance(x, str)]
    return []


def is_object(schema: object) -> bool:
    return isinstance(schema, dict) and _is_object(schema)
