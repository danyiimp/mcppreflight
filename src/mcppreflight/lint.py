from __future__ import annotations

from dataclasses import replace

from .model import Finding, Tool, severity_rank
from .rules import PROVIDERS, check_core, check_provider, check_security

ALIASES = {"grok": "xai", "claude": "anthropic", "google": "gemini"}
DEFAULT_PROVIDERS = ("openai", "anthropic", "xai", "gemini")


def resolve_providers(names: list[str]) -> list[str]:
    out = []
    for n in names:
        n = ALIASES.get(n.strip().lower(), n.strip().lower())
        if not n:
            continue
        if n == "all":
            out.extend(DEFAULT_PROVIDERS)
            continue
        if n not in PROVIDERS:
            raise ValueError(f"unknown provider {n!r}; choose from {', '.join(sorted(PROVIDERS))} or 'all'")
        out.append(n)
    return list(dict.fromkeys(out))


def lint(
    tools: list[Tool],
    providers: list[str] | tuple[str, ...] = DEFAULT_PROVIDERS,
    openai_strict: bool = False,
    security: bool = True,
    ignore: set[str] | None = None,
    include_unverified: bool = False,
) -> list[Finding]:
    findings = check_core(tools)
    for p in providers:
        findings += check_provider(
            p, tools, strict=(p == "openai" and openai_strict), include_unverified=include_unverified
        )
    if security:
        findings += check_security(tools)
    ignore = ignore or set()
    findings = [f for f in findings if f.rule not in ignore and f.rule.split("/")[0] not in ignore]
    # stable, de-duplicated, most severe first
    seen = set()
    unique = []
    for f in findings:
        key = (f.rule, f.tool, f.path, f.message)
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return sorted(_stamp_origin(unique, tools), key=lambda f: (-severity_rank(f.severity), f.tool, f.rule, f.path))


def _stamp_origin(findings: list[Finding], tools: list[Tool]) -> list[Finding]:
    """Prefix tool labels with the server name when every tool of that name shares one."""
    origins: dict[str, set[str]] = {}
    for tool in tools:
        if tool.name and tool.origin:
            origins.setdefault(tool.name, set()).add(tool.origin)
    if not origins:
        return findings
    stamped = []
    for finding in findings:
        found = origins.get(finding.tool)
        if found and len(found) == 1 and finding.tool != "(all tools)":
            stamped.append(replace(finding, tool=f"{next(iter(found))}/{finding.tool}"))
        else:
            stamped.append(finding)
    return stamped
