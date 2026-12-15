from __future__ import annotations

import json
from collections import Counter

from . import __version__
from .model import Finding, severity_rank

_ICON = {"error": "E", "warning": "W", "info": "I"}


def summary(findings: list[Finding]) -> str:
    c = Counter(f.severity for f in findings)
    return f"{c['error']} error(s), {c['warning']} warning(s), {c['info']} info"


def estimate_tokens(raw_tools: list[dict]) -> int:
    """Rough size of the tool definitions sent with every request (~4 chars per token)."""
    return len(json.dumps(raw_tools, ensure_ascii=False)) // 4


def render_budget_text(budget) -> str:
    """Plain-text tool budget. ``budget`` is a :class:`mcppreflight.budget.BudgetReport`."""
    lines = ["tool budget:"]
    if not budget.servers:
        lines.append("  (no servers loaded)")
    for server in budget.servers:
        lines.append(f"  {server.name}: {server.tools} tool(s), ~{server.estimated_tokens:,} tokens")
    lines.append(f"  combined: {budget.tools} tool(s), ~{budget.estimated_tokens:,} tokens")
    for lim in budget.limits:
        if lim.max_tools is None:
            lines.append(f"  {lim.provider}: no documented hard tool cap")
        elif lim.over_by:
            trim = ", ".join(lim.trim) if lim.trim else "(see findings)"
            lines.append(f"  {lim.provider}: {lim.tools}/{lim.max_tools} tools, over by {lim.over_by}; trim: {trim}")
        else:
            lines.append(f"  {lim.provider}: {lim.tools}/{lim.max_tools} tools, within limit")
    return "\n".join(lines)


def render_text(
    findings: list[Finding],
    n_tools: int,
    source: str,
    min_severity: str = "warning",
    tokens: int | None = None,
    budget=None,
) -> str:
    shown = [f for f in findings if severity_rank(f.severity) >= severity_rank(min_severity)]
    size = f", ~{tokens:,} tokens of definitions" if tokens is not None else ""
    lines = [f"mcppreflight {__version__}: {n_tools} tool(s) from {source}{size}"]
    if budget is not None:
        lines.append(render_budget_text(budget))
    current = None
    for f in sorted(shown, key=lambda f: (f.tool, -severity_rank(f.severity), f.rule)):
        if f.tool != current:
            current = f.tool
            lines.append(f"\n{f.tool}")
        loc = f" at {f.path}" if f.path else ""
        lines.append(f"  {_ICON[f.severity]} {f.rule}{loc}: {f.message}")
    hidden = len(findings) - len(shown)
    tail = f"\n{summary(findings)}"
    if hidden:
        tail += f" ({hidden} below '{min_severity}' hidden; use --min-severity info)"
    lines.append(tail)
    return "\n".join(lines)


def render_json(findings: list[Finding], n_tools: int, source: str, tokens: int | None = None, budget=None) -> str:
    c = Counter(f.severity for f in findings)
    payload = {
        "tool": "mcppreflight",
        "version": __version__,
        "source": source,
        "tools": n_tools,
        "estimated_tokens": tokens,
        "summary": {s: c[s] for s in ("error", "warning", "info")},
        "findings": [f.to_dict() for f in findings],
    }
    if budget is not None:
        payload["budget"] = budget.to_dict()
    return json.dumps(payload, indent=2, ensure_ascii=False)


def _esc(s: str) -> str:
    return s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def render_github(findings: list[Finding], source: str, min_severity: str = "warning") -> str:
    """GitHub Actions workflow commands: shown as annotations on the run."""
    level = {"error": "error", "warning": "warning", "info": "notice"}
    out = []
    for f in findings:
        if severity_rank(f.severity) < severity_rank(min_severity):
            continue
        title = _esc(f"{f.rule} ({f.tool})")
        msg = f.message + (f" at {f.path}" if f.path else "")
        out.append(f"::{level[f.severity]} file={_esc(source)},title={title}::{_esc(msg)}")
    out.append(summary(findings))
    return "\n".join(out)


def render_sarif(findings: list[Finding], source: str) -> str:
    level = {"error": "error", "warning": "warning", "info": "note"}
    rules = sorted({f.rule for f in findings})
    results = [
        {
            "ruleId": f.rule,
            "level": level[f.severity],
            "message": {"text": f"[{f.tool}] {f.message}" + (f" at {f.path}" if f.path else "")},
            "locations": [{"physicalLocation": {"artifactLocation": {"uri": source}}}],
        }
        for f in findings
    ]
    return json.dumps(
        {
            "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
            "version": "2.1.0",
            "runs": [
                {
                    "tool": {
                        "driver": {
                            "name": "mcppreflight",
                            "version": __version__,
                            "informationUri": "https://github.com/danyiimp/mcppreflight",
                            "rules": [{"id": r} for r in rules],
                        }
                    },
                    "results": results,
                }
            ],
        },
        indent=2,
        ensure_ascii=False,
    )
