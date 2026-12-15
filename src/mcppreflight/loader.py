"""Load tool definitions from the shapes people actually have lying around."""

from __future__ import annotations

import json
from typing import Any

from .model import Tool


class LoadError(Exception):
    pass


_SCHEMA_KEYS = ("inputSchema", "input_schema", "parameters")


def _tool_list(data: Any) -> list:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        if "result" in data and isinstance(data["result"], dict):  # JSON-RPC tools/list response
            return _tool_list(data["result"])
        if isinstance(data.get("tools"), list):
            return data["tools"]
        if "name" in data and any(k in data for k in _SCHEMA_KEYS):  # single tool
            return [data]
    raise LoadError('expected a list of tools, {"tools": [...]}, or a JSON-RPC tools/list response')


def normalize(entry: Any) -> Tool:
    if not isinstance(entry, dict):
        return Tool(name="", description=None, schema=None, raw={}, has_schema=False)
    # OpenAI-style wrapper: {"type": "function", "function": {...}}
    if entry.get("type") == "function" and isinstance(entry.get("function"), dict):
        entry = entry["function"]
    for key in _SCHEMA_KEYS:
        if key in entry:
            return Tool(
                name=entry.get("name") or "",
                description=entry.get("description"),
                schema=entry[key],
                raw=entry,
            )
    return Tool(
        name=entry.get("name") or "",
        description=entry.get("description"),
        schema=None,
        raw=entry,
        has_schema=False,
    )


def load_tools(text: str) -> list[Tool]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LoadError(f"invalid JSON: {exc}") from exc
    return [normalize(t) for t in _tool_list(data)]


def coerce_tools(tools: Any) -> list[Tool]:
    """Accept the shapes gateways already have: Tool objects, tool dicts, or JSON text."""
    if isinstance(tools, Tool):
        return [tools]
    if isinstance(tools, str):
        return load_tools(tools)
    if isinstance(tools, dict):
        return load_tools(json.dumps(tools))
    if isinstance(tools, list):
        if all(isinstance(t, Tool) for t in tools):
            return list(tools)
        return load_tools(json.dumps(tools))
    raise LoadError(f"cannot read tools from {type(tools).__name__}")
