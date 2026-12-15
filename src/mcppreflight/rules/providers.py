"""Provider-specific constraints.

Every rule cites the page it came from. Provider rules change; the date each
profile was last checked is in ``CHECKED``. Please open an issue if one is stale.
"""

from __future__ import annotations

import re

from ..model import Finding, Tool
from ..walk import is_object, types_of, walk
from .gemini import check_gemini

OPENAI_FC = "https://platform.openai.com/docs/guides/function-calling"
OPENAI_SO = "https://platform.openai.com/docs/guides/structured-outputs#supported-schemas"
ANTHROPIC = "https://docs.claude.com/en/docs/agents-and-tools/tool-use/implement-tool-use"
XAI_SO = "https://docs.x.ai/docs/guides/structured-outputs"
XAI_FC = "https://docs.x.ai/docs/guides/function-calling"
# Quoted tool-calling failures implemented below:
#   https://github.com/anomalyco/opencode/issues/23704
#   https://github.com/vercel/ai/issues/14678
#   https://github.com/openclaw/openclaw/pull/32080
#   https://github.com/bastani-inc/atomic/issues/8041

CHECKED = {"openai": "2026-12-15", "anthropic": "2026-12-15", "xai": "2026-12-15"}

_OPENAI_NAME = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
_ANTHROPIC_NAME = re.compile(r"^[a-zA-Z0-9_-]{1,128}$")
OPENAI_MAX_TOOLS = 128
# Function calling guide, checked 2026-12-15: "A request can include up to a
# maximum of 1,000 tools. Requests over the limit are rejected with a 400 error."
XAI_MAX_TOOLS = 1000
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
    """Flag a root that *is* a combinator, not an object that also has one.

    OpenAI structured outputs: "Root objects must not be ``anyOf`` and must be
    an object." The rejected examples are a root whose schema is the union
    itself (``{"anyOf": [...]}``), which is what ``z.discriminatedUnion`` emits.
    https://platform.openai.com/docs/guides/structured-outputs#supported-schemas

    A root that is ``type: object`` and also carries ``anyOf``/``oneOf`` is a
    different shape. OpenAI accepts it. v0.1.0 flagged that shape
    (``openai/root-combinator``) on the Better Stack ``create_monitor`` tool in
    bastani-inc/atomic#8041; that was a false positive. xAI rejects that same
    shape for a different reason (see ``xai/root-union-branch``).
    """
    s = tool.schema
    if not isinstance(s, dict):
        return []
    if "object" in types_of(s):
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


def check_openai(tools: list[Tool], strict: bool = False, include_unverified: bool = False) -> list[Finding]:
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


def check_anthropic(tools: list[Tool], strict: bool = False, include_unverified: bool = False) -> list[Finding]:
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


# openclaw/openclaw#32080 blamed these for a generic HTTP 502 ("Invalid arguments
# passed to the model") and cited a structured-outputs page that, on 2026-12-15,
# says the opposite: minLength/maxLength/minItems/maxItems are enforced, and
# minContains/maxContains are accepted but not enforced (see _XAI_NOT_ENFORCED).
# The 502 quote does not name a keyword. Off unless include_unverified=True.
_XAI_UNVERIFIED = ("minLength", "maxLength", "minItems", "maxItems", "minContains", "maxContains")
_XAI_UNVERIFIED_DOCS = {
    "minLength": "enforced",
    "maxLength": "enforced",
    "minItems": "enforced",
    "maxItems": "enforced",
    "minContains": "accepted but not enforced",
    "maxContains": "accepted but not enforced",
}


def _xai_branch_is_object(branch: object) -> bool:
    """True when a root anyOf/oneOf branch is an object xAI can compile.

    Function calling guide: a root anyOf/oneOf works when every branch is itself
    an object. atomic#8041: branches that only carry ``required`` (no ``type``)
    are rejected even when the parent is ``type: object``, because xAI does not
    inherit that type. Adding ``"type": "object"`` to each branch is accepted.
    A ``$ref`` branch is not flagged; the issue's own fix leaves refs alone.
    """
    if not isinstance(branch, dict):
        return False
    if any(isinstance(branch.get(k), str) for k in ("$ref", "ref")):
        return True
    return branch.get("type") == "object"


def check_xai(tools: list[Tool], strict: bool = False, include_unverified: bool = False) -> list[Finding]:
    out: list[Finding] = []
    if len(tools) > XAI_MAX_TOOLS:
        out.append(
            Finding(
                "xai/too-many-tools",
                "error",
                "(all tools)",
                f"{len(tools)} tools; xAI accepts at most {XAI_MAX_TOOLS} per request (HTTP 400 over the limit)",
                provider="xai",
                docs=XAI_FC,
            )
        )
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
        # Root anyOf/oneOf with a non-object branch. Quoted (atomic#8041, grok-4.7):
        #   400 "Failed to start sampling: [invalid_client_tool_schema] ... tool
        #   parameter root must be an object type (root schema is an anyOf/oneOf
        #   union with a non-object branch)"
        # Also the function-calling guide: a union with a non-object branch is a 400.
        for key in ("anyOf", "oneOf"):
            branches = s.get(key)
            if not isinstance(branches, list):
                continue
            for bi, branch in enumerate(branches):
                if _xai_branch_is_object(branch):
                    continue
                out.append(
                    Finding(
                        "xai/root-union-branch",
                        "error",
                        label,
                        f"root {key} branch {bi} is not type object; xAI returns HTTP 400 "
                        "[invalid_client_tool_schema] tool parameter root must be an object type "
                        "(root schema is an anyOf/oneOf union with a non-object branch)",
                        path=f"/{key}/{bi}",
                        provider="xai",
                        docs=XAI_FC,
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
            # Quoted tool-calling 400 (opencode#23704 and vercel/ai#14678):
            #   [xAI] Invalid request content: Schema validation failed:
            #   [standard_violation] /properties/properties/additionalProperties:
            #   property schema 'false' is not supported
            # The structured-outputs page (checked 2026-12-15) also rejects a
            # property schema of `false`, lists `additionalProperties` as an
            # enforced keyword, and uses `additionalProperties: false` in its
            # json_schema examples. Those examples disagree with the quoted tool
            # error. This follows the quoted tool-calling failure. Ignore
            # xai/additional-properties-false if the endpoint you call accepts it.
            if n.get("additionalProperties") is False:
                out.append(
                    Finding(
                        "xai/additional-properties-false",
                        "error",
                        label,
                        "additionalProperties false is rejected on xAI tool calls (HTTP 400): "
                        "[standard_violation] property schema 'false' is not supported",
                        path=f"{node.path}/additionalProperties",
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
            if include_unverified:
                for key in _XAI_UNVERIFIED:
                    if key in n:
                        how = _XAI_UNVERIFIED_DOCS[key]
                        out.append(
                            Finding(
                                "xai/unverified-keyword",
                                "warning",
                                label,
                                f"{key!r} is unverified: openclaw/openclaw#32080 blamed a generic HTTP 502 "
                                "('Invalid arguments passed to the model') on it, but the structured-outputs "
                                f"page checked 2026-12-15 lists it as {how}. Off unless --include-unverified.",
                                path=f"{node.path}/{key}",
                                provider="xai",
                                docs=XAI_SO,
                            )
                        )
    return out


PROVIDERS = {"openai": check_openai, "anthropic": check_anthropic, "xai": check_xai, "gemini": check_gemini}


def check_provider(
    name: str, tools: list[Tool], strict: bool = False, include_unverified: bool = False
) -> list[Finding]:
    return PROVIDERS[name](tools, strict=strict, include_unverified=include_unverified)
