"""Gemini function-declaration schema subset.

Checked 2026-12-15 against:

- https://docs.cloud.google.com/gemini/platform/models/tools/function-calling
  "We support the following attributes: ``type``, ``nullable``, ``required``,
  ``format``, ``description``, ``properties``, ``items``, ``enum``, ``anyOf``,
  ``$ref``, and ``$defs``. Remaining attributes are not supported."
  ``anyOf`` and ``$ref`` / ``$defs`` are supported. GenerateContent's OpenAPI
  schema spells the reference keywords ``ref`` and ``defs`` (no ``$``); the
  Interactions API uses standard ``$ref`` / ``$defs``. ``ref`` must name a
  direct child of ``defs``; external references are not allowed. Nested schema
  depth is at most 32. Recursion in ``defs`` may unfold at most twice; a
  self-reference is how that recursion is written, so a self-ref is not flagged.
- https://docs.cloud.google.com/gemini-enterprise-agent-platform/reference/models/function-calling
  Function name: must start with a letter or underscore; ``a-z``, ``A-Z``,
  ``0-9``, underscores, dots, or dashes; maximum length 64.
  ``Schema.type`` is one enum value, not an array.
  ``Schema.enum`` is ``string[]``.
  "The maximum number of function declarations that can be provided with the
  request is 128."

Keywords Google's own ``from_func`` example emits (``title``, ``default``,
``property_ordering``) are warnings: the subset page does not list them, but
the same guide's generated schema contains them, so they are not treated as a
hard rejection.
"""

from __future__ import annotations

import re

from ..model import Finding, Tool
from ..walk import walk

GEMINI_FC = "https://docs.cloud.google.com/gemini/platform/models/tools/function-calling"
GEMINI_REF = "https://docs.cloud.google.com/gemini-enterprise-agent-platform/reference/models/function-calling"

CHECKED = "2026-12-15"

# Function-calling reference: max length 64, must start with a letter or '_'.
_GEMINI_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$")
GEMINI_MAX_TOOLS = 128
GEMINI_MAX_DEPTH = 32

_GEMINI_TYPES = {
    "string",
    "integer",
    "boolean",
    "number",
    "array",
    "object",
    "STRING",
    "INTEGER",
    "BOOLEAN",
    "NUMBER",
    "ARRAY",
    "OBJECT",
}

# Explicitly supported, so never flagged: type, nullable, required, format,
# description, properties, items, enum, anyOf, $ref, $defs, ref, defs.
_UNSUPPORTED_ERROR = (
    "additionalProperties",
    "oneOf",
    "allOf",
    "not",
    "$schema",
    "$id",
    "$comment",
    "pattern",
    "minLength",
    "maxLength",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minItems",
    "maxItems",
    "uniqueItems",
    "prefixItems",
    "contains",
    "minContains",
    "maxContains",
    "patternProperties",
    "propertyNames",
    "unevaluatedProperties",
    "unevaluatedItems",
    "minProperties",
    "maxProperties",
    "dependentRequired",
    "dependentSchemas",
    "dependencies",
    "if",
    "then",
    "else",
    "const",
    "contentMediaType",
    "contentEncoding",
    "examples",
)
# Present in the guide's own from_func schema, so not a hard error.
_UNSUPPORTED_WARNING = ("title", "default", "propertyOrdering", "property_ordering", "example")

_DIRECT_DEF = re.compile(r"^#/(?:\$defs|defs)/([^/]+)$")


def check_gemini(tools: list[Tool], strict: bool = False, include_unverified: bool = False) -> list[Finding]:
    out: list[Finding] = []
    if len(tools) > GEMINI_MAX_TOOLS:
        out.append(
            Finding(
                "gemini/too-many-tools",
                "error",
                "(all tools)",
                f"{len(tools)} tools; Gemini accepts at most {GEMINI_MAX_TOOLS} function declarations per request",
                provider="gemini",
                docs=GEMINI_REF,
            )
        )
    for i, tool in enumerate(tools):
        label = tool.name or f"<tool #{i}>"
        if tool.name and not _GEMINI_NAME.match(tool.name):
            out.append(
                Finding(
                    "gemini/name-pattern",
                    "error",
                    label,
                    "name must start with a letter or underscore and match "
                    "^[A-Za-z_][A-Za-z0-9_.-]{0,63}$ (max 64; dots and dashes allowed)",
                    provider="gemini",
                    docs=GEMINI_REF,
                )
            )
        if isinstance(tool.schema, dict):
            out.extend(_schema(tool.schema, label))
    return out


def _schema(schema: dict, label: str) -> list[Finding]:
    out: list[Finding] = []
    deepest = 0
    deep_path = ""
    for node in walk(schema):
        if node.depth > deepest:
            deepest = node.depth
            deep_path = node.path
        n = node.schema
        if not isinstance(n, dict):
            continue
        typ = n.get("type")
        if isinstance(typ, list):
            out.append(
                Finding(
                    "gemini/type-array",
                    "error",
                    label,
                    "type must be a single value (use nullable: true instead of a type array)",
                    path=f"{node.path}/type",
                    provider="gemini",
                    docs=GEMINI_REF,
                )
            )
        elif isinstance(typ, str) and typ not in _GEMINI_TYPES:
            out.append(
                Finding(
                    "gemini/type-unknown",
                    "error",
                    label,
                    f"type {typ!r} is not a Gemini schema type (string, integer, boolean, number, array, object)",
                    path=f"{node.path}/type",
                    provider="gemini",
                    docs=GEMINI_REF,
                )
            )
        enum = n.get("enum")
        if isinstance(enum, list) and any(not isinstance(v, str) for v in enum):
            out.append(
                Finding(
                    "gemini/enum-type",
                    "error",
                    label,
                    "enum values must be strings (Schema.enum is string[])",
                    path=f"{node.path}/enum",
                    provider="gemini",
                    docs=GEMINI_REF,
                )
            )
        for key in _UNSUPPORTED_ERROR:
            if key in n:
                out.append(
                    Finding(
                        "gemini/unsupported-keyword",
                        "error",
                        label,
                        f"{key!r} is not in the function-declaration schema subset",
                        path=f"{node.path}/{key}",
                        provider="gemini",
                        docs=GEMINI_FC,
                    )
                )
        for key in _UNSUPPORTED_WARNING:
            if key in n:
                out.append(
                    Finding(
                        "gemini/unsupported-keyword",
                        "warning",
                        label,
                        f"{key!r} is not in the supported subset (the guide's own from_func example "
                        "emits title/default/property_ordering, so this is not a hard rejection)",
                        path=f"{node.path}/{key}",
                        provider="gemini",
                        docs=GEMINI_FC,
                    )
                )
        for key in ("$ref", "ref"):
            ref = n.get(key)
            if isinstance(ref, str):
                out.extend(_ref(ref, f"{node.path}/{key}", label))
    if deepest > GEMINI_MAX_DEPTH:
        out.append(
            Finding(
                "gemini/schema-depth",
                "error",
                label,
                f"nested schema depth {deepest} exceeds {GEMINI_MAX_DEPTH}",
                path=deep_path or "/",
                provider="gemini",
                docs=GEMINI_FC,
            )
        )
    return out


def _ref(ref: str, path: str, label: str) -> list[Finding]:
    if ref.startswith(("http://", "https://")) or not ref.startswith("#"):
        return [
            Finding(
                "gemini/ref-target",
                "error",
                label,
                "external ref is not allowed; ref must be a direct child of defs",
                path=path,
                provider="gemini",
                docs=GEMINI_FC,
            )
        ]
    if not _DIRECT_DEF.match(ref):
        return [
            Finding(
                "gemini/ref-target",
                "error",
                label,
                "ref must name a direct child of defs (for example #/$defs/Name or #/defs/Name)",
                path=path,
                provider="gemini",
                docs=GEMINI_FC,
            )
        ]
    return []
