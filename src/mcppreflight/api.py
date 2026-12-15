"""Importable API for gateways that want to check tools before a model request.

.. code-block:: python

    from mcppreflight import lint_tools, tool_budget, audit_config

    findings = lint_tools(tools, providers=["openai", "gemini", "xai"])
    report = tool_budget([("filesystem", fs_tools), ("github", gh_tools)])
    audit = audit_config("mcp.json")

``lint_tools`` is the pre-request call: it does not launch any servers.
``tool_budget`` is the same check split by server, so the report can say which
servers to trim. ``audit_config`` launches the servers in a client config.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .budget import COUNT_RULES, BudgetReport, tool_budget
from .config import ServerSpec, load_client_config
from .lint import DEFAULT_PROVIDERS, lint, resolve_providers
from .loader import coerce_tools, normalize
from .model import Finding, Tool, severity_rank
from .remote import RemoteError, fetch_tools_http
from .stdio import StdioError, fetch_tools


@dataclass
class AuditResult:
    source: str
    tools: list[Tool]
    findings: list[Finding]
    budget: BudgetReport
    loaded: int


def lint_tools(
    tools,
    *,
    providers: list[str] | tuple[str, ...] = DEFAULT_PROVIDERS,
    openai_strict: bool = False,
    security: bool = True,
    ignore: set[str] | list[str] | tuple[str, ...] = (),
    include_unverified: bool = False,
) -> list[Finding]:
    """Lint tool definitions a gateway is about to send.

    ``tools`` may be MCP tool dicts, a ``{"tools": [...]}`` document, a JSON
    string of either, or :class:`~mcppreflight.model.Tool` objects.
    """
    return lint(
        coerce_tools(tools),
        resolve_providers(list(providers)),
        openai_strict,
        security,
        set(ignore),
        include_unverified,
    )


def audit_config(
    path: str | Path,
    *,
    providers: list[str] | tuple[str, ...] = DEFAULT_PROVIDERS,
    openai_strict: bool = False,
    security: bool = True,
    ignore: set[str] | list[str] | tuple[str, ...] = (),
    include_unverified: bool = False,
    timeout: float = 30.0,
) -> AuditResult:
    """Load every enabled server in a client config, then lint the combined set."""
    text = Path(path).read_text(encoding="utf-8")
    return audit_servers(
        load_client_config(text),
        source=str(path),
        providers=providers,
        openai_strict=openai_strict,
        security=security,
        ignore=ignore,
        include_unverified=include_unverified,
        timeout=timeout,
    )


def audit_servers(
    specs: list[ServerSpec],
    *,
    source: str,
    providers: list[str] | tuple[str, ...] = DEFAULT_PROVIDERS,
    openai_strict: bool = False,
    security: bool = True,
    ignore: set[str] | list[str] | tuple[str, ...] = (),
    include_unverified: bool = False,
    timeout: float = 30.0,
    fetch_stdio=fetch_tools,
    fetch_http=fetch_tools_http,
) -> AuditResult:
    names = resolve_providers(list(providers))
    ignored = set(ignore)
    load_findings: list[Finding] = []
    groups: list[tuple[str, list[Tool]]] = []
    for spec in specs:
        if spec.disabled:
            continue
        if spec.has_placeholder():
            load_findings.append(
                Finding(
                    "client/unresolved-input",
                    "error",
                    spec.name,
                    "config contains an unresolved ${...} placeholder; mcppreflight does not prompt for inputs",
                    provider="client",
                )
            )
            continue
        try:
            if spec.transport == "stdio":
                env = {**os.environ, **spec.env} if spec.env else None
                res = fetch_stdio(list(spec.command), timeout=timeout, env=env)
            else:
                res = fetch_http(spec.url, headers=spec.headers, timeout=timeout, transport=spec.transport)
        except (StdioError, RemoteError, OSError) as exc:
            load_findings.append(
                Finding(
                    "client/server-error",
                    "error",
                    spec.name,
                    f"could not load tools: {exc}",
                    provider="client",
                )
            )
            continue
        parsed: list[Tool] = []
        for raw in res.tools:
            tool = normalize(raw)
            tool.origin = spec.name
            parsed.append(tool)
        if res.noise_lines:
            load_findings.append(
                Finding(
                    "core/stdout-noise",
                    "warning",
                    spec.name,
                    f"server printed {len(res.noise_lines)} non-JSON-RPC line(s) on stdout "
                    f"(first: {res.noise_lines[0][:80]!r}); this breaks strict stdio clients",
                )
            )
        groups.append((spec.name, parsed))

    flat = [tool for _name, tools in groups for tool in tools]
    schema = lint(flat, names, openai_strict, security, ignored, include_unverified) if flat or groups else []
    # Count limits are re-emitted by the budget with the servers to trim.
    schema = [f for f in schema if f.rule not in COUNT_RULES]
    budget = tool_budget(groups, providers=names)
    budget_findings = [f for f in budget.findings if _kept(f, ignored)]
    findings = _sort([f for f in load_findings if _kept(f, ignored)] + schema + budget_findings)
    return AuditResult(source, flat, findings, budget, loaded=len(groups))


def _kept(finding: Finding, ignore: set[str]) -> bool:
    return finding.rule not in ignore and finding.rule.split("/")[0] not in ignore


def _sort(findings: list[Finding]) -> list[Finding]:
    return sorted(findings, key=lambda f: (-severity_rank(f.severity), f.tool, f.rule, f.path))
