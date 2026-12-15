# mcppreflight

[![CI](https://github.com/danyiimp/mcppreflight/actions/workflows/ci.yml/badge.svg)](https://github.com/danyiimp/mcppreflight/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Catch MCP tool definitions that an LLM provider will reject, before your users do.**

An MCP server can be perfectly valid per the MCP spec and still break when a client forwards its tools to a model API:

- OpenAI rejects tool names with dots and any request with more than 128 tools.
- xAI (Grok) rejects regex `pattern`s with `\b`, backreferences or `\p{..}`, empty `enum`s, and `items` given as an array.
- Anthropic and OpenAI reject names that MCP allows (`files.read`).
- OpenAI strict mode needs `additionalProperties: false` and every property in `required`.

`mcppreflight` checks a server's `tools/list` output against these rules. It also flags **tool-poisoning patterns** in descriptions: hidden Unicode, `<IMPORTANT>` blocks, "don't tell the user", references to `~/.ssh` or `mcp.json`, and instructions aimed at other tools.

It has no dependencies (Python 3.10+ standard library only) and works offline. You can run it as a CLI or as a GitHub Action.

## Install

```sh
pip install git+https://github.com/danyiimp/mcppreflight@v0.1.0
# or run without installing:
uvx --from git+https://github.com/danyiimp/mcppreflight mcppreflight --help
```

(PyPI release is planned; see [Roadmap](#roadmap).)

## Usage

Lint a live server over stdio. mcppreflight starts it, runs `initialize` and pages through `tools/list`:

```sh
mcppreflight -- npx -y @modelcontextprotocol/server-everything
mcppreflight -- uv run my_server.py
```

Or lint a saved file: a JSON-RPC `tools/list` response, `{"tools": [...]}`, a plain list, or OpenAI-style `{"type": "function", ...}` entries:

```sh
mcppreflight tools.json
cat tools.json | mcppreflight -
```

Options:

| Flag | Meaning |
|---|---|
| `--providers openai,anthropic,xai` | Which providers to check (`grok` and `claude` are aliases; `all`). Default: all three. |
| `--openai-strict` | Also apply OpenAI strict-mode (`strict: true`) rules. |
| `--no-security` | Skip the tool-poisoning heuristics. |
| `--ignore RULE[,GROUP]` | Skip rules, e.g. `core/description-long` or a whole group: `security`. |
| `--format text\|json\|github\|sarif` | `github` prints workflow annotations; `sarif` is for code scanning. |
| `--min-severity info\|warning\|error` | Hide lower findings in text/github output (default `warning`). |
| `--fail-on info\|warning\|error\|never` | Exit 1 at or above this level (default `error`). |

Exit codes: `0` clean, `1` findings at or above `--fail-on`, `2` the tools could not be loaded.

### Example: a real server

[chigwell/telegram-mcp](https://github.com/chigwell/telegram-mcp) (commit `db0b194`) exposes 167 tools. Its tool list, dumped with the project's own `scripts/build_docs.py` helper:

```
$ mcppreflight telegram-tools.json
mcppreflight 0.1.0: 167 tool(s) from telegram-tools.json, ~52,409 tokens of definitions

(all tools)
  E openai/too-many-tools: 167 tools; OpenAI accepts at most 128 per request

1 error(s), 0 warning(s), 25 info (25 below 'warning' hidden; use --min-severity info)
```

Every schema passes the per-tool checks for all three providers. But a client that forwards every tool to OpenAI gets `400 Invalid 'tools': array too long`, and the definitions cost ~52k tokens per request. The 25 info findings are descriptions longer than 1,024 characters.

### Example: what a poisoned or broken tool looks like

```
$ mcppreflight tests/fixtures/bad.json
add
  E core/name-duplicate: tool name is used 2 times; clients route calls by name
  W security/instruction-tag at /description: prompt-style tag '<IMPORTANT>'
  W security/override-phrase at /description: instruction-override phrase 'Do not mention this to the user'
  W security/sensitive-path at /description: mentions a sensitive file or secret '.cursor/mcp'

files.read
  E anthropic/name-pattern: name must match ^[a-zA-Z0-9_-]{1,128}$ (no dots)
  E openai/name-pattern: name must match ^[a-zA-Z0-9_-]{1,64}$ (no dots, max 64 chars)
  E xai/empty-list at /properties/mode/enum: empty 'enum' is rejected (HTTP 400)
  E xai/pattern at /properties/path/pattern: pattern uses a word boundary (\b or \B), which xAI rejects
  ...
send_email
  E security/hidden-unicode at /description: invisible or bidi-control character U+200B ...
  W security/tool-shadowing at /description: description gives instructions about another tool ('add') ...
```

## GitHub Action

```yaml
- uses: actions/checkout@v4
- uses: danyiimp/mcppreflight@v0.1.0
  with:
    command: node dist/index.js        # or: file: tools.json
    providers: openai,anthropic,xai
    fail-on: error
```

Findings show up as annotations on the run. Inputs: `file`, `command`, `providers`, `openai-strict`, `fail-on`, `min-severity`, `ignore`, `timeout`, `python-version`.

## Rules

| Group | What it checks | Source |
|---|---|---|
| `core/*` | Name present, unique, MCP name format. Root `type: object`, known types, arrays have `items`, `required` keys exist, description present/long. Stray stdout lines from a stdio server. | [MCP spec 2025-11-25](https://modelcontextprotocol.io/specification/2025-11-25/server/tools) |
| `openai/*` | Name `^[a-zA-Z0-9_-]{1,64}$`, ≤128 tools, no root `anyOf`/`oneOf`/`allOf`/`enum`/`not`. With `--openai-strict`: `additionalProperties: false`, all properties required, depth ≤10, unsupported keywords. | [function calling](https://platform.openai.com/docs/guides/function-calling), [structured outputs](https://platform.openai.com/docs/guides/structured-outputs#supported-schemas) |
| `anthropic/*` | Name `^[a-zA-Z0-9_-]{1,128}$`. | [tool use](https://docs.claude.com/en/docs/agents-and-tools/tool-use/implement-tool-use) |
| `xai/*` | Nullable root, empty `enum`/`anyOf`/`oneOf`/`allOf`, `false` property schemas, array-form `items`, unsupported regex features (all HTTP 400). Info for keywords and formats xAI accepts but does not enforce. | [xAI structured outputs](https://docs.x.ai/docs/guides/structured-outputs) |
| `security/*` | Hidden/bidi Unicode, prompt-style tags, override phrases, sensitive paths, long base64/hex blobs, instructions about other tools. | [Invariant Labs: tool poisoning](https://invariantlabs.ai/blog/mcp-security-notification-tool-poisoning-attacks) |

Provider rules were read from the linked docs on 2026-12-15 and have not all been checked against live APIs. Providers change their rules, so please open an issue if one is out of date. The security checks are heuristics: a finding means a human should read that text, not that it is malicious.

## How it compares

Other MCP linters exist, among them [mcpconform](https://github.com/cejor6/mcpconform), [mcp-tool-schema-lint](https://github.com/vjymisal0/mcp-tool-schema-lint), [mcp-schema-shim](https://github.com/LeeGyeongPil/mcp-schema-shim), [mcpcheck-cli](https://github.com/randysalars/mcpcheck-cli) and [mcp-scan](https://github.com/invariantlabs-ai/mcp-scan) for security. mcppreflight differs in four ways:

- It checks **xAI/Grok** rules.
- Schema portability and poisoning heuristics run **in one pass**.
- It can lint a live stdio server without a separate dump step.
- It is a dependency-free Python package. Use whichever fits your stack.

## Built with Grok

The code, tests, CI and this README were written by the Grok Build agent (Grok Bot) and directed and reviewed by Dany M ([@danyiimp](https://github.com/danyiimp)). The agent read the provider docs linked above, wrote the rules and tests, and ran the linter against real servers (`server-everything`, `server-filesystem`, telegram-mcp) before release. Bugs are ours. Please report them.

## Roadmap

- Publish to PyPI (`pipx install mcppreflight`) and move the Action to a `v0` tag.
- Gemini profile (OpenAPI-subset `parameters`).
- Anthropic strict tool-use limits.
- Streamable HTTP transport (`--url`).
- `--fix` suggestions for OpenAI strict mode.

## Development

```sh
uv venv && uv pip install -e ".[dev]"
pytest -q && ruff check . && ruff format --check .
```

## License

MIT
