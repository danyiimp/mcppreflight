"""Provider-specific constraints.

Every rule cites the page it came from. Provider rules change; the date each
profile was last checked is in ``CHECKED``. Please open an issue if one is stale.
"""

from __future__ import annotations

import re

from ..model import Finding, Tool
from ..walk import is_object, types_of, walk

OPENAI_FC = "https://platform.openai.com/docs/guides/function-calling"
OPENAI_SO = "https://platform.openai.com/docs/guides/structured-outputs#supported-schemas"
ANTHROPIC = "https://docs.claude.com/en/docs/agents-and-tools/tool-use/implement-tool-use"
XAI_SO = "https://docs.x.ai/docs/guides/structured-outputs"

CHECKED = {"openai": "2026-12-15", "anthropic": "2026-12-15", "xai": "2026-12-15"}

_OPENAI_NAME = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
_ANTHROPIC_NAME = re.compile(r"^[a-zA-Z0-9_-]{1,128}$")
OPENAI_MAX_TOOLS = 128
OPENAI_STRICT_MAX_DEPTH = 10
_OPENAI_STRICT_UNSUPPORTED = ("allOf", "not", "if", "then", "else", "dependentRequired", "dependentSchemas")
_COMBINATORS = ("anyOf", "oneOf", "allOf", "not", "enum")

_XAI_FORMATS = {
    "date",
    "time",
    "date-time",
    "duration",
    "email",
    "hostname",
    "ipv4",
    "ipv6",
    "uuid",
    "uri",
    "uri-reference",
    "uri-template",
    "json-pointer",
    "relative-json-pointer",
}
_XAI_NOT_ENFORCED = (
    "not",
    "if",
    "then",
    "else",
    "multipleOf",
    "dependentRequired",
    "dependentSchemas",
    "uniqueItems",
    "contains",
    "minContains",
    "maxContains",
)


def _root_combinator(tool: Tool, label: str, provider: str, docs: str) -> list[Finding]:
    s = tool.schema
    if not isinstance(s, dict):
        return []
    bad = [k for k in _COMBINATORS if k in s]
    if bad:
        return [
            Finding(
                f"{provider}/root-combinator",
                "error",
                label,
                f"{', '.join(bad)} at the root of the schema is rejected; root must be a plain object",
                provider=provider,
                docs=docs,
            )
        ]
    return []


def check_openai(tools: list[Tool], strict: bool = False) -> list[Finding]:
    out: list[Finding] = []
    if len(tools) > OPENAI_MAX_TOOLS:
        out.append(
            Finding(
                "openai/too-many-tools",
                "error",
                "(all tools)",
                f"{len(tools)} tools; OpenAI accepts at most {OPENAI_MAX_TOOLS} per request",
                provider="openai",
                docs=OPENAI_FC,
            )
        )
    for i, tool in enumerate(tools):
        label = tool.name or f"<tool #{i}>"
        if tool.name and not _OPENAI_NAME.match(tool.name):
            out.append(
                Finding(
                    "openai/name-pattern",
                    "error",
                    label,
                    "name must match ^[a-zA-Z0-9_-]{1,64}$ (no dots, max 64 chars)",
                    provider="openai",
                    docs=OPENAI_FC,
                )
            )
        out.extend(_root_combinator(tool, label, "openai", OPENAI_FC))
        if strict and isinstance(tool.schema, dict):
            out.extend(_openai_strict(tool.schema, label))
    return out


def _openai_strict(schema: dict, label: str) -> list[Finding]:
    out: list[Finding] = []
    for node in walk(schema):
        s = node.schema
        if not isinstance(s, dict):
            continue
        if is_object(s):
            if s.get("additionalProperties") is not False:
                out.append(
                    Finding(
                        "openai/strict-additional-properties",
                        "error",
                        label,
                        'strict mode needs "additionalProperties": false on every object',
                        path=node.path or "/",
                        provider="openai",
                        docs=OPENAI_SO,
                    )
                )
            props = s.get("properties") if isinstance(s.get("properties"), dict) else {}
            missing = [p for p in props if p not in (s.get("required") or [])]
            if missing:
                out.append(
                    Finding(
                        "openai/strict-all-required",
                        "error",
                        label,
                        "strict mode needs every property in required (make optional ones "
                        f"nullable instead): {', '.join(missing)}",
                        path=node.path or "/",
                        provider="openai",
                        docs=OPENAI_SO,
                    )
                )
            if node.depth > OPENAI_STRICT_MAX_DEPTH:
                out.append(
                    Finding(
                        "openai/strict-depth",
                        "error",
                        label,
                        f"object nesting depth {node.depth} exceeds {OPENAI_STRICT_MAX_DEPTH}",
                        path=node.path,
                        provider="openai",
                        docs=OPENAI_SO,
                    )
                )
        for key in _OPENAI_STRICT_UNSUPPORTED:
            if key in s:
                out.append(
                    Finding(
                        "openai/strict-unsupported-keyword",
                        "error",
                        label,
                        f"{key!r} is not supported in strict mode",
                        path=f"{node.path}/{key}",
                        provider="openai",
                        docs=OPENAI_SO,
                    )
                )
    return out


def check_anthropic(tools: list[Tool], strict: bool = False) -> list[Finding]:
    out: list[Finding] = []
    for i, tool in enumerate(tools):
        label = tool.name or f"<tool #{i}>"
        if tool.name and not _ANTHROPIC_NAME.match(tool.name):
            out.append(
                Finding(
                    "anthropic/name-pattern",
                    "error",
                    label,
                    "name must match ^[a-zA-Z0-9_-]{1,128}$ (no dots)",
                    provider="anthropic",
                    docs=ANTHROPIC,
                )
            )
    return out


# ---- xAI / Grok -----------------------------------------------------------

_BACKREF = re.compile(r"\\[1-9]|\\k<")
_UNICODE_PROP = re.compile(r"\\[pP]\{")
_WORD_BOUNDARY = re.compile(r"\\[bB]")
_LOOKBEHIND = re.compile(r"\(\?<[=!]")


def _strip_escaped_backslashes(pattern: str) -> str:
    return pattern.replace("\\\\", "")


def _ecma_to_python(pattern: str) -> str:
    p = re.sub(r"\(\?<([A-Za-z_][A-Za-z0-9_]*)>", r"(?P<\1>", pattern)
    p = re.sub(r"\\u\{([0-9A-Fa-f]{1,6})\}", lambda m: f"\\U{int(m.group(1), 16):08x}", p)
    return p


def check_pattern(pattern: str) -> tuple[str, str] | None:
    """Return (severity, message) if xAI would reject or ignore the pattern."""
    bare = _strip_escaped_backslashes(pattern)
    if _BACKREF.search(bare):
        return "error", "pattern uses a backreference, which xAI rejects with HTTP 400"
    if _UNICODE_PROP.search(bare):
        return "error", r"pattern uses a Unicode property escape (\p{..}), which xAI rejects"
    # \b inside a character class means backspace, which is fine
    outside_classes = re.sub(r"\[(?:\\.|[^\]])*\]", "", bare)
    if _WORD_BOUNDARY.search(outside_classes):
        return "error", r"pattern uses a word boundary (\b or \B), which xAI rejects"
    if _LOOKBEHIND.search(bare):
        return "warning", "pattern uses lookbehind: accepted, but xAI does not enforce the pattern"
    try:
        re.compile(_ecma_to_python(pattern))
    except re.error as exc:
        return "warning", f"pattern does not compile ({exc}); xAI rejects invalid regexes"
    return None


def check_xai(tools: list[Tool], strict: bool = False) -> list[Finding]:
    out: list[Finding] = []
    for i, tool in enumerate(tools):
        label = tool.name or f"<tool #{i}>"
        s = tool.schema
        if not isinstance(s, dict):
            continue
        if "null" in types_of(s):
            out.append(
                Finding(
                    "xai/root-nullable",
                    "error",
                    label,
                    "tool parameters whose root is nullable are rejected (HTTP 400)",
                    path="/type",
                    provider="xai",
                    docs=XAI_SO,
                )
            )
        for node in walk(s):
            n = node.schema
            if n is False and node.parent_key == "properties":
                out.append(
                    Finding(
                        "xai/false-property",
                        "error",
                        label,
                        "a property with schema `false` is rejected (HTTP 400)",
                        path=node.path,
                        provider="xai",
                        docs=XAI_SO,
                    )
                )
            if not isinstance(n, dict):
                continue
            for key in ("enum", "anyOf", "oneOf", "allOf"):
                if isinstance(n.get(key), list) and not n[key]:
                    out.append(
                        Finding(
                            "xai/empty-list",
                            "error",
                            label,
                            f"empty {key!r} is rejected (HTTP 400)",
                            path=f"{node.path}/{key}",
                            provider="xai",
                            docs=XAI_SO,
                        )
                    )
            if isinstance(n.get("items"), list):
                out.append(
                    Finding(
                        "xai/items-array",
                        "error",
                        label,
                        '"items" as an array is rejected; use "prefixItems"',
                        path=f"{node.path}/items",
                        provider="xai",
                        docs=XAI_SO,
                    )
                )
            pat = n.get("pattern")
            if isinstance(pat, str):
                res = check_pattern(pat)
                if res:
                    out.append(
                        Finding(
                            "xai/pattern",
                            res[0],
                            label,
                            res[1],
                            path=f"{node.path}/pattern",
                            provider="xai",
                            docs=XAI_SO,
                        )
                    )
            ref = n.get("$ref")
            if isinstance(ref, str) and ref.startswith(("http://", "https://")):
                out.append(
                    Finding(
                        "xai/external-ref",
                        "info",
                        label,
                        "external $ref is accepted but not enforced",
                        path=f"{node.path}/$ref",
                        provider="xai",
                        docs=XAI_SO,
                    )
                )
            fmt = n.get("format")
            if isinstance(fmt, str) and fmt not in _XAI_FORMATS:
                out.append(
                    Finding(
                        "xai/format-not-enforced",
                        "info",
                        label,
                        f"format {fmt!r} is accepted but not enforced",
                        path=f"{node.path}/format",
                        provider="xai",
                        docs=XAI_SO,
                    )
                )
            for key in _XAI_NOT_ENFORCED:
                if key in n:
                    out.append(
                        Finding(
                            "xai/keyword-not-enforced",
                            "info",
                            label,
                            f"{key!r} is accepted but output is not guaranteed to satisfy it",
                            path=f"{node.path}/{key}",
                            provider="xai",
                            docs=XAI_SO,
                        )
                    )
    return out


PROVIDERS = {"openai": check_openai, "anthropic": check_anthropic, "xai": check_xai}


def check_provider(name: str, tools: list[Tool], strict: bool = False) -> list[Finding]:
    return PROVIDERS[name](tools, strict=strict)
