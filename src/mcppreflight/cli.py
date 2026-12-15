from __future__ import annotations

import argparse
import sys

from . import __version__
from .lint import DEFAULT_PROVIDERS, lint, resolve_providers
from .loader import LoadError, load_tools, normalize
from .model import Finding, severity_rank
from .report import estimate_tokens, render_github, render_json, render_sarif, render_text
from .stdio import StdioError, fetch_tools

EPILOG = """examples:
  mcppreflight tools.json
  mcppreflight tools.json --providers openai --openai-strict
  mcppreflight --format github -- npx -y @modelcontextprotocol/server-everything
  mcppreflight -- uv run my_server.py

exit codes: 0 = clean, 1 = findings at or above --fail-on, 2 = could not load tools
"""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="mcppreflight",
        description="Lint MCP tool definitions against OpenAI, Anthropic and xAI (Grok) "
        "schema rules, and flag tool-poisoning patterns in descriptions.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("file", nargs="?", help="tools JSON file ('-' for stdin). Omit when using '-- CMD'.")
    p.add_argument(
        "--providers",
        default=",".join(DEFAULT_PROVIDERS),
        help="comma list: openai, anthropic, xai (alias grok), or all (default: %(default)s)",
    )
    p.add_argument("--openai-strict", action="store_true", help="also check OpenAI strict-mode rules")
    p.add_argument("--no-security", action="store_true", help="skip tool-poisoning heuristics")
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

    extra: list[Finding] = []
    try:
        if cmd:
            res = fetch_tools(cmd, timeout=args.timeout)
            tools = [normalize(t) for t in res.tools]
            name = res.server_info.get("name") or cmd[0]
            source = f"{name} (stdio: {' '.join(cmd)})"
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
        elif args.file:
            if args.file == "-":
                text, source = sys.stdin.read(), "<stdin>"
            else:
                with open(args.file, encoding="utf-8") as fh:
                    text, source = fh.read(), args.file
            tools = load_tools(text)
        else:
            build_parser().print_usage(sys.stderr)
            print("mcppreflight: give a tools JSON file or '-- <server command>'", file=sys.stderr)
            return 2
    except (OSError, LoadError, StdioError) as exc:
        print(f"mcppreflight: {exc}", file=sys.stderr)
        return 2

    ignore = {x.strip() for x in args.ignore.split(",") if x.strip()}
    findings = extra + lint(tools, providers, args.openai_strict, not args.no_security, ignore)
    findings = [f for f in findings if f.rule not in ignore]

    tokens = estimate_tokens([t.raw for t in tools])
    if args.format == "json":
        print(render_json(findings, len(tools), source, tokens))
    elif args.format == "sarif":
        print(render_sarif(findings, source))
    elif args.format == "github":
        print(render_github(findings, source, args.min_severity))
    else:
        print(render_text(findings, len(tools), source, args.min_severity, tokens))

    if args.fail_on == "never":
        return 0
    threshold = severity_rank(args.fail_on)
    return 1 if any(severity_rank(f.severity) >= threshold for f in findings) else 0


if __name__ == "__main__":
    raise SystemExit(main())
