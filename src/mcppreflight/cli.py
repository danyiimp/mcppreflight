from __future__ import annotations

import argparse
import sys

from . import __version__
from .api import audit_config
from .config import ConfigError
from .lint import DEFAULT_PROVIDERS, lint, resolve_providers
from .loader import LoadError, load_tools, normalize
from .model import Finding, severity_rank
from .remote import RemoteError, fetch_tools_http
from .report import estimate_tokens, render_budget_text, render_github, render_json, render_sarif, render_text
from .stdio import StdioError, fetch_tools

EPILOG = """examples:
  mcppreflight tools.json
  mcppreflight tools.json --providers openai --openai-strict
  mcppreflight --config ~/.cursor/mcp.json
  mcppreflight --url https://example.com/mcp --header "Authorization: Bearer $TOKEN"
  mcppreflight --format github -- npx -y @modelcontextprotocol/server-everything
  mcppreflight -- uv run my_server.py

exit codes: 0 = clean, 1 = findings at or above --fail-on, 2 = could not load tools
"""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="mcppreflight",
        description="Lint MCP tool definitions against OpenAI, Anthropic, xAI (Grok) and "
        "Gemini schema rules, and flag tool-poisoning patterns in descriptions. "
        "Pass --config to budget every server in a client mcp.json.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("file", nargs="?", help="tools JSON file ('-' for stdin). Omit when using '-- CMD'.")
    p.add_argument("--config", help="client MCP config (Claude Desktop, Cursor mcp.json, or VS Code mcp.json)")
    p.add_argument("--url", help="one streamable-HTTP MCP server (SSE is used when the server is the old transport)")
    p.add_argument("--header", action="append", default=[], help="HTTP header 'Name: value' (repeatable), with --url")
    p.add_argument(
        "--providers",
        default=",".join(DEFAULT_PROVIDERS),
        help="comma list: openai, anthropic, xai (alias grok), gemini (alias google), or all (default: %(default)s)",
    )
    p.add_argument("--openai-strict", action="store_true", help="also check OpenAI strict-mode rules")
    p.add_argument("--no-security", action="store_true", help="skip tool-poisoning heuristics")
    p.add_argument(
        "--include-unverified",
        action="store_true",
        help="also run rules whose quoted report and the current provider docs disagree",
    )
    p.add_argument(
        "--ignore", default="", help="comma list of rule ids or groups to skip, e.g. core/description-long,security"
    )
    p.add_argument("--format", choices=("text", "json", "github", "sarif"), default="text")
    p.add_argument(
        "--min-severity",
        choices=("info", "warning", "error"),
        default="warning",
        help="hide findings below this level in text/github output (default: %(default)s)",
    )
    p.add_argument(
        "--fail-on",
        choices=("info", "warning", "error", "never"),
        default="error",
        help="exit 1 if any finding is at or above this level (default: %(default)s)",
    )
    p.add_argument("--timeout", type=float, default=30.0, help="seconds to wait for a stdio server")
    p.add_argument("--version", action="version", version=f"mcppreflight {__version__}")
    return p


def _parse_headers(items: list[str]) -> dict[str, str]:
    out = {}
    for item in items:
        if ":" not in item:
            raise ValueError(f"header {item!r} is not 'Name: value'")
        key, val = item.split(":", 1)
        if not key.strip():
            raise ValueError(f"header {item!r} has an empty name")
        out[key.strip()] = val.strip()
    return out


def _emit(args, findings, tools, source, budget) -> None:
    tokens = budget.estimated_tokens if budget is not None else estimate_tokens([t.raw for t in tools])
    if args.format == "json":
        print(render_json(findings, len(tools), source, tokens, budget))
    elif args.format == "sarif":
        print(render_sarif(findings, source))
    elif args.format == "github":
        if budget is not None:
            print(render_budget_text(budget))
        print(render_github(findings, source, args.min_severity))
    else:
        print(render_text(findings, len(tools), source, args.min_severity, tokens, budget))


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd: list[str] = []
    if "--" in argv:
        i = argv.index("--")
        argv, cmd = argv[:i], argv[i + 1 :]
    args = build_parser().parse_args(argv)
    try:
        providers = resolve_providers(args.providers.split(","))
    except ValueError as exc:
        print(f"mcppreflight: {exc}", file=sys.stderr)
        return 2

    ignore = {x.strip() for x in args.ignore.split(",") if x.strip()}
    sources = [bool(args.file), bool(args.config), bool(args.url), bool(cmd)]
    if sum(sources) != 1:
        build_parser().print_usage(sys.stderr)
        print(
            "mcppreflight: give exactly one of a tools file, --config, --url, or '-- <server command>'",
            file=sys.stderr,
        )
        return 2
    if args.header and not args.url:
        print("mcppreflight: --header is only used with --url", file=sys.stderr)
        return 2

    extra: list[Finding] = []
    budget = None
    try:
        if args.config:
            audit = audit_config(
                args.config,
                providers=providers,
                openai_strict=args.openai_strict,
                security=not args.no_security,
                ignore=ignore,
                include_unverified=args.include_unverified,
                timeout=args.timeout,
            )
            tools, findings, source, budget = audit.tools, audit.findings, audit.source, audit.budget
            if audit.loaded == 0:
                _emit(args, findings, tools, source, budget)
                print("mcppreflight: no servers in the config could be loaded", file=sys.stderr)
                return 2
        elif args.url or cmd:
            if args.url:
                headers = _parse_headers(args.header)
                res = fetch_tools_http(args.url, headers=headers, timeout=args.timeout)
                name = res.server_info.get("name") or args.url
                source = f"{name} (http: {args.url})"
            else:
                res = fetch_tools(cmd, timeout=args.timeout)
                name = res.server_info.get("name") or cmd[0]
                source = f"{name} (stdio: {' '.join(cmd)})"
            tools = [normalize(t) for t in res.tools]
            if res.noise_lines:
                extra.append(
                    Finding(
                        "core/stdout-noise",
                        "warning",
                        "(all tools)",
                        f"server printed {len(res.noise_lines)} non-JSON-RPC line(s) on stdout "
                        f"(first: {res.noise_lines[0][:80]!r}); this breaks strict stdio clients",
                    )
                )
            findings = extra + lint(
                tools, providers, args.openai_strict, not args.no_security, ignore, args.include_unverified
            )
        else:
            if args.file == "-":
                text, source = sys.stdin.read(), "<stdin>"
            else:
                with open(args.file, encoding="utf-8") as fh:
                    text, source = fh.read(), args.file
            tools = load_tools(text)
            findings = lint(tools, providers, args.openai_strict, not args.no_security, ignore, args.include_unverified)
    except (OSError, LoadError, StdioError, RemoteError, ConfigError, ValueError) as exc:
        print(f"mcppreflight: {exc}", file=sys.stderr)
        return 2

    findings = [f for f in findings if f.rule not in ignore and f.rule.split("/")[0] not in ignore]
    _emit(args, findings, tools, source, budget)

    if args.fail_on == "never":
        return 0
    threshold = severity_rank(args.fail_on)
    return 1 if any(severity_rank(f.severity) >= threshold for f in findings) else 0


if __name__ == "__main__":
    raise SystemExit(main())
