"""Provider-independent checks: MCP spec + plain JSON Schema sanity."""

from __future__ import annotations

import re
from collections import Counter

from ..model import Finding, Tool
from ..walk import is_object, types_of, walk

MCP_SPEC = "https://modelcontextprotocol.io/specification/2025-11-25/server/tools"
# MCP spec 2025-11-25: names SHOULD be 1-128 chars of A-Z a-z 0-9 _ - .
_MCP_NAME = re.compile(r"^[A-Za-z0-9_.\-]{1,128}$")
_JSON_TYPES = {"string", "number", "integer", "boolean", "object", "array", "null"}
LONG_DESCRIPTION = 1024


def check_core(tools: list[Tool]) -> list[Finding]:
    out: list[Finding] = []
    counts = Counter(t.name for t in tools if t.name)
    for name, n in counts.items():
        if n > 1:
            out.append(
                Finding(
                    "core/name-duplicate",
                    "error",
                    name,
                    f"tool name is used {n} times; clients route calls by name",
                    docs=MCP_SPEC,
                )
            )
    for i, tool in enumerate(tools):
        label = tool.name or f"<tool #{i}>"
        if not tool.name:
            out.append(Finding("core/name-missing", "error", label, "tool has no name", docs=MCP_SPEC))
        elif not _MCP_NAME.match(tool.name):
            out.append(
                Finding(
                    "core/name-format",
                    "warning",
                    label,
                    "name should be 1-128 chars of letters, digits, '_', '-', '.'",
                    docs=MCP_SPEC,
                )
            )
        if not tool.description or not str(tool.description).strip():
            out.append(
                Finding(
                    "core/description-missing",
                    "warning",
                    label,
                    "no description: models pick tools by their description",
                )
            )
        elif len(tool.description) > LONG_DESCRIPTION:
            out.append(
                Finding(
                    "core/description-long",
                    "info",
                    label,
                    f"description is {len(tool.description)} chars; it is sent with every request",
                )
            )
        out.extend(_check_schema(tool, label))
    return out


def _check_schema(tool: Tool, label: str) -> list[Finding]:
    if not tool.has_schema:
        return [Finding("core/schema-missing", "error", label, "tool has no inputSchema", docs=MCP_SPEC)]
    schema = tool.schema
    if not isinstance(schema, dict):
        return [Finding("core/schema-not-object", "error", label, "inputSchema must be a JSON object")]
    out: list[Finding] = []
    if schema.get("type") != "object":
        out.append(
            Finding(
                "core/root-type",
                "error",
                label,
                f'inputSchema root must have "type": "object" (got {schema.get("type")!r})',
                path="/type",
                docs=MCP_SPEC,
            )
        )
    for node in walk(schema):
        s = node.schema
        if not isinstance(s, dict):
            continue
        for t in types_of(s):
            if t not in _JSON_TYPES:
                out.append(
                    Finding(
                        "core/unknown-type", "error", label, f"unknown JSON Schema type {t!r}", path=node.path + "/type"
                    )
                )
        if "array" in types_of(s) and "items" not in s and "prefixItems" not in s:
            out.append(
                Finding(
                    "core/array-items",
                    "warning",
                    label,
                    "array without items: several providers reject or mis-handle it",
                    path=node.path,
                )
            )
        req = s.get("required")
        if req is not None and not isinstance(req, list):
            out.append(
                Finding("core/required-type", "error", label, "required must be a list", path=node.path + "/required")
            )
        elif isinstance(req, list) and is_object(s):
            props = s.get("properties") if isinstance(s.get("properties"), dict) else {}
            for key in req:
                if key not in props and not s.get("patternProperties") and s.get("additionalProperties") is not True:
                    out.append(
                        Finding(
                            "core/required-undefined",
                            "warning",
                            label,
                            f"required key {key!r} is not in properties",
                            path=node.path + "/required",
                        )
                    )
    return out
