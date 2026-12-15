from __future__ import annotations

from .model import Finding, Tool, severity_rank
from .rules import PROVIDERS, check_core, check_provider, check_security

ALIASES = {"grok": "xai", "claude": "anthropic"}
DEFAULT_PROVIDERS = ("openai", "anthropic", "xai")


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
) -> list[Finding]:
    findings = check_core(tools)
    for p in providers:
        findings += check_provider(p, tools, strict=(p == "openai" and openai_strict))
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
    return sorted(unique, key=lambda f: (-severity_rank(f.severity), f.tool, f.rule, f.path))
