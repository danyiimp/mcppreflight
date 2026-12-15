"""Combined tool budgets for a client that mounts several MCP servers.

Limits below are copied from provider docs or from a quoted API error. A cap
that is not in either place is left unset and does not fail the run.

Checked 2026-12-15:

- OpenAI: Chat Completions ``functions`` is ``maxItems`` 128
  (https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create/).
  Clients also get ``Invalid 'tools': array too long`` / ``array_above_max_length``
  at 128 tools. The ``tools`` field on that page does not repeat ``maxItems``.
- Gemini: "The maximum number of function declarations that can be provided
  with the request is 128."
  https://docs.cloud.google.com/gemini-enterprise-agent-platform/reference/models/function-calling
- xAI: "A request can include up to a maximum of 1,000 tools. Requests over
  the limit are rejected with a 400 error."
  https://docs.x.ai/docs/guides/function-calling
- Anthropic: the Messages API returns ``available_tools_limit_exceeded`` when
  tools exceed a limit on number or size, and does not publish the number
  (https://platform.claude.com/docs/en/api/messages/create). Tool search docs
  say selection degrades past 30–50 tools and suggest tool search above 10
  tools or about 10,000 tokens of definitions
  (https://platform.claude.com/docs/en/agents-and-tools/tool-use/tool-search-tool).
  Those are advisories, not a hard cap. Strict tool use allows at most 20
  tools with ``strict: true``; this linter does not know which tools are strict.
"""

from __future__ import annotations

from dataclasses import dataclass

from .lint import resolve_providers
from .loader import coerce_tools
from .model import Finding
from .report import estimate_tokens
from .rules.gemini import GEMINI_MAX_TOOLS, GEMINI_REF
from .rules.providers import OPENAI_FC, OPENAI_MAX_TOOLS, XAI_FC, XAI_MAX_TOOLS

ANTHROPIC_MESSAGES = "https://platform.claude.com/docs/en/api/messages/create"
ANTHROPIC_SEARCH = "https://platform.claude.com/docs/en/agents-and-tools/tool-use/tool-search-tool"

# Same rule ids check_* emits for a flat tool list, so --ignore applies once.
COUNT_RULES = {"openai/too-many-tools", "gemini/too-many-tools", "xai/too-many-tools"}

# Documented advisory, not a rejection. See the module docstring.
_ANTHROPIC_ADVISORY_TOOLS = 50
_ANTHROPIC_ADVISORY_TOKENS = 10_000


@dataclass(frozen=True)
class ServerUsage:
    name: str
    tools: int
    estimated_tokens: int

    def to_dict(self) -> dict:
        return {"name": self.name, "tools": self.tools, "estimated_tokens": self.estimated_tokens}


@dataclass(frozen=True)
class LimitResult:
    provider: str
    max_tools: int | None
    tools: int
    over_by: int
    trim: tuple[str, ...]
    verified: bool
    docs: str
    note: str

    def to_dict(self) -> dict:
        return {
            "provider": self.provider,
            "max_tools": self.max_tools,
            "tools": self.tools,
            "over_by": self.over_by,
            "trim": list(self.trim),
            "verified": self.verified,
            "docs": self.docs,
            "note": self.note,
        }


@dataclass
class BudgetReport:
    tools: int
    estimated_tokens: int
    servers: list[ServerUsage]
    limits: list[LimitResult]
    findings: list[Finding]

    def to_dict(self) -> dict:
        return {
            "tools": self.tools,
            "estimated_tokens": self.estimated_tokens,
            "servers": [s.to_dict() for s in self.servers],
            "providers": [lim.to_dict() for lim in self.limits],
        }


def suggest_trim(servers: list[ServerUsage], max_tools: int) -> tuple[str, ...]:
    """Drop the largest servers first until the remainder fits."""
    total = sum(s.tools for s in servers)
    if total <= max_tools:
        return ()
    ranked = sorted(servers, key=lambda s: (-s.tools, s.name))
    dropped: list[str] = []
    remaining = total
    for server in ranked:
        if remaining <= max_tools:
            break
        dropped.append(server.name)
        remaining -= server.tools
    return tuple(dropped)


def tool_budget(
    servers: list[tuple[str, object]], *, providers: list[str] | tuple[str, ...] | None = None
) -> BudgetReport:
    """Count tools and approximate tokens for each server against provider caps.

    ``servers`` is ``(name, tools)`` pairs. ``tools`` is any shape
    :func:`mcppreflight.loader.coerce_tools` accepts. Token estimates use the
    same ~4 characters per token heuristic as the CLI and are not a provider limit.
    """
    names = resolve_providers(list(providers if providers is not None else ("openai", "anthropic", "xai", "gemini")))
    usage: list[ServerUsage] = []
    flat_raw: list[dict] = []
    for name, tools in servers:
        parsed = coerce_tools(tools)
        raw = [
            t.raw if t.raw else {"name": t.name, "description": t.description, "inputSchema": t.schema} for t in parsed
        ]
        flat_raw.extend(raw)
        usage.append(ServerUsage(name, len(parsed), estimate_tokens(raw)))
    total = sum(s.tools for s in usage)
    tokens = estimate_tokens(flat_raw)
    limits = [_limit(p, usage, total, tokens) for p in names]
    findings = []
    for lim in limits:
        finding = _finding(lim, usage, tokens)
        if finding is not None:
            findings.append(finding)
    return BudgetReport(total, tokens, usage, limits, findings)


def _limit(provider: str, servers: list[ServerUsage], total: int, tokens: int) -> LimitResult:
    if provider == "openai":
        return _hard(
            provider,
            OPENAI_MAX_TOOLS,
            total,
            servers,
            OPENAI_FC,
            "documented functions maxItems 128; tools arrays fail at the same count",
        )
    if provider == "gemini":
        return _hard(
            provider,
            GEMINI_MAX_TOOLS,
            total,
            servers,
            GEMINI_REF,
            "documented maximum of 128 function declarations per request",
        )
    if provider == "xai":
        return _hard(
            provider,
            XAI_MAX_TOOLS,
            total,
            servers,
            XAI_FC,
            "documented maximum of 1,000 tools per request (HTTP 400 over the limit)",
        )
    if provider == "anthropic":
        return LimitResult(
            "anthropic",
            None,
            total,
            0,
            (),
            False,
            ANTHROPIC_SEARCH,
            "no published tool-count cap (available_tools_limit_exceeded). "
            f"Advisory: selection degrades past 30–50 tools; tool search is suggested above 10 tools "
            f"or ~{_ANTHROPIC_ADVISORY_TOKENS:,} tokens (this request: {total} tools, ~{tokens:,} tokens). "
            "At most 20 tools may set strict: true; that is not checked here.",
        )
    return LimitResult(provider, None, total, 0, (), False, "", "no documented tool cap")


def _hard(provider: str, max_tools: int, total: int, servers: list[ServerUsage], docs: str, note: str) -> LimitResult:
    over = max(0, total - max_tools)
    trim = suggest_trim(servers, max_tools) if over else ()
    return LimitResult(provider, max_tools, total, over, trim, True, docs, note)


def _finding(lim: LimitResult, servers: list[ServerUsage], tokens: int) -> Finding | None:
    if lim.provider == "anthropic" and (lim.tools > _ANTHROPIC_ADVISORY_TOOLS or tokens > _ANTHROPIC_ADVISORY_TOKENS):
        return Finding(
            "anthropic/tool-budget-advisory",
            "info",
            "(all tools)",
            lim.note,
            provider="anthropic",
            docs=lim.docs,
        )
    if not lim.verified or lim.max_tools is None or lim.over_by <= 0:
        return None
    by_name = {s.name: s for s in servers}
    parts = []
    for name in lim.trim:
        server = by_name.get(name)
        if server and server.tools > lim.max_tools:
            parts.append(f"{name} ({server.tools} tools, over the limit on its own)")
        elif server:
            parts.append(f"{name} ({server.tools} tools)")
        else:
            parts.append(name)
    trim = ", ".join(parts) if parts else "no server list was provided"
    return Finding(
        f"{lim.provider}/too-many-tools",
        "error",
        "(all tools)",
        f"{lim.tools} tools across {len(servers)} server(s); "
        f"{lim.provider} accepts at most {lim.max_tools} per request. Trim (largest first): {trim}.",
        provider=lim.provider,
        docs=lim.docs,
    )
