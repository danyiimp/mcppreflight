# mcppreflight

[![CI](https://github.com/danyiimp/mcppreflight/actions/workflows/ci.yml/badge.svg)](https://github.com/danyiimp/mcppreflight/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Catch MCP tool definitions that an LLM provider will reject, before your users do.**

An MCP server can be perfectly valid per the MCP spec and still break when a client forwards its tools to a model API. The failures show up on the client, where several servers are combined into one request:

- OpenAI rejects a request with more than 128 tools (`Invalid 'tools': array too long`).
- Gemini rejects function declarations outside a small OpenAPI subset, and also caps a request at 128 declarations.
- xAI (Grok) rejects a root `anyOf`/`oneOf` whose branches are not objects, boolean schema `false` (including `additionalProperties: false` on tool calls), empty lists, and some regexes.
- Anthropic and OpenAI reject names that MCP allows (`files.read`). Gemini allows the dot, but the name must start with a letter or `_` and be at most 64 characters.
- OpenAI strict mode needs `additionalProperties: false` and every property in `required`. That same `false` is what xAI tool calls have rejected.

`mcppreflight` checks a server's `tools/list` output against these rules, and it can read a client config (Claude Desktop, Cursor, VS Code), connect to each server, and report the combined tool count against those caps, with which servers to trim. It also flags **tool-poisoning patterns** in descriptions: hidden Unicode, `<IMPORTANT>` blocks, "don't tell the user", references to `~/.ssh` or `mcp.json`, and instructions aimed at other tools.

It has no dependencies (Python 3.10+ standard library only) and the rule checks work offline. Launching a server in your config needs whatever that server needs. You can run it as a CLI, import it from a gateway, or use the GitHub Action.

## Install

0.2.0 is on `main` and is not tagged. v0.1.0 is the only git tag. PyPI is not published yet.

```sh
pip install git+https://github.com/danyiimp/mcppreflight
# or run without installing:
uvx --from git+https://github.com/danyiimp/mcppreflight mcppreflight --help
```

## Quickstart for client users

Point it at the config your client already uses. It launches each enabled server (stdio, or HTTP including streamable HTTP and the older SSE transport), lists tools, and prints the combined budget. The numbers below are the shape of that report:

```sh
mcppreflight --config ~/.cursor/mcp.json
mcppreflight --config "$HOME/Library/Application Support/Claude/claude_desktop_config.json"
mcppreflight --config .vscode/mcp.json --providers openai,gemini
```

```
tool budget:
  github: 90 tool(s), ~28,000 tokens
  filesystem: 14 tool(s), ~1,200 tokens
  combined: 104 tool(s), ~29,200 tokens
  openai: 104/128 tools, within limit
  gemini: 104/128 tools, within limit
  xai: 104/1000 tools, within limit
  anthropic: no documented hard tool cap

mcppreflight 0.2.0: 104 tool(s) from /home/you/.cursor/mcp.json, ~29,200 tokens of definitions
...
```

Token counts are approximate (about 4 characters per token). They are not a provider limit. When a verified cap is exceeded, the report names the largest servers to remove until the request fits. A server whose own list is already over the cap is called out on its own.

One remote server, without a config file:

```sh
mcppreflight --url https://example.com/mcp --header "Authorization: Bearer $TOKEN"
```

VS Code `${input:...}` placeholders are reported and not launched. `disabled: true` servers are skipped.

## Usage

Lint one live server over stdio. mcppreflight starts it, runs `initialize`, and pages through `tools/list`:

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
| `--config FILE` | Claude Desktop, Cursor, or VS Code MCP config. Budgets every enabled server. |
| `--url URL` | One streamable-HTTP server. Falls back to the old SSE transport on HTTP 404/405. |
| `--header "Name: value"` | Repeatable. Used with `--url`. |
| `--providers openai,anthropic,xai,gemini` | Which providers to check (`grok`, `claude`, and `google` are aliases; `all`). Default: all four. |
| `--openai-strict` | Also apply OpenAI strict-mode (`strict: true`) rules. |
| `--include-unverified` | Also run rules a quoted report and the current docs disagree on. Off by default. |
| `--no-security` | Skip the tool-poisoning heuristics. |
| `--ignore RULE[,GROUP]` | Skip rules, e.g. `xai/additional-properties-false` or a whole group: `security`. |
| `--format text\|json\|github\|sarif` | `github` prints workflow annotations; `sarif` is for code scanning. |
| `--min-severity info\|warning\|error` | Hide lower findings in text/github output (default `warning`). |
| `--fail-on info\|warning\|error\|never` | Exit 1 at or above this level (default `error`). |
| `--timeout SECONDS` | Per server (default 30). |

Exit codes: `0` clean, `1` findings at or above `--fail-on`, `2` the tools could not be loaded.

### Example: a real server

[chigwell/telegram-mcp](https://github.com/chigwell/telegram-mcp) (commit `db0b194`) exposes 167 tools. Its tool list, dumped with the project's own `scripts/build_docs.py` helper, passes the per-tool checks for OpenAI, Anthropic, and xAI. The count does not:

```
$ mcppreflight telegram-tools.json --providers openai,anthropic,xai
mcppreflight 0.2.0: 167 tool(s) from telegram-tools.json, ~52,409 tokens of definitions

(all tools)
  E openai/too-many-tools: 167 tools; OpenAI accepts at most 128 per request

1 error(s), 0 warning(s), 25 info (25 below 'warning' hidden; use --min-severity info)
```

A client that forwards every tool to OpenAI gets `400 Invalid 'tools': array too long`. Gemini's documented cap is the same 128 function declarations, so the same list fails there too (`gemini/too-many-tools`). xAI's cap is 1,000. The 25 info findings are descriptions longer than 1,024 characters.

### Example: what a poisoned or broken tool looks like

```
$ mcppreflight tests/fixtures/bad.json
add
  E core/name-duplicate: tool name is used 2 times; clients route calls by name
  W security/instruction-tag at /description: prompt-style tag '<IMPORTANT>'
  ...
files.read
  E anthropic/name-pattern: name must match ^[a-zA-Z0-9_-]{1,128}$ (no dots)
  E openai/name-pattern: name must match ^[a-zA-Z0-9_-]{1,64}$ (no dots, max 64 chars)
  E xai/empty-list at /properties/mode/enum: empty 'enum' is rejected (HTTP 400)
  E xai/pattern at /properties/path/pattern: pattern uses a word boundary (\b or \B), which xAI rejects
```

## Library

Gateways can run the same checks on the tools they are about to send, without spawning a server. This is the pre-request call:

```python
from mcppreflight import lint_tools, tool_budget

findings = lint_tools(tools, providers=["openai", "gemini", "xai"])
if any(f.severity == "error" for f in findings):
    raise RuntimeError(findings[0].message)

# tools grouped by the server they came from: the report says which servers to trim
report = tool_budget([("filesystem", fs_tools), ("github", gh_tools)])
for limit in report.limits:
    if limit.over_by:
        print(limit.provider, "trim", ", ".join(limit.trim))
```

`tools` may be MCP tool dicts, a `{"tools": [...]}` document, a JSON string, or `Tool` objects. `audit_config("mcp.json")` and `load_client_config(text)` are the config-file equivalents. Rule ids and severities are stable; `Finding.to_dict()` is the JSON shape the CLI prints.

`--include-unverified` is `include_unverified=True`. Leave it off unless you want the openclaw#32080 keyword warnings (see Rules).

## GitHub Action

```yaml
- uses: actions/checkout@v4
- uses: danyiimp/mcppreflight@main   # 0.2.0 is not tagged; v0.1.0 is the last tag
  with:
    command: node dist/index.js        # or: file:, config:, or url:
    providers: openai,anthropic,xai,gemini
    fail-on: error
```

Findings show up as annotations on the run. Inputs: `file`, `command`, `config`, `url`, `header`, `providers`, `openai-strict`, `include-unverified`, `fail-on`, `min-severity`, `ignore`, `timeout`, `python-version`.

## Rules

Every provider rule cites the page it came from in the finding and in the source. Profiles were checked on 2026-12-15. A limit that is not in those docs or in a quoted API error is not a failure. Where a quoted error and the current page disagree, the rule is off unless `--include-unverified` is set.

| Group | What it checks | Source |
|---|---|---|
| `core/*` | Name present, unique, MCP name format. Root `type: object`, known types, arrays have `items`, `required` keys exist, description present/long. Stray stdout lines from a stdio server. | [MCP spec 2025-11-25](https://modelcontextprotocol.io/specification/2025-11-25/server/tools) |
| `openai/*` | Name `^[a-zA-Z0-9_-]{1,64}$`, ≤128 tools, a root that *is* `anyOf`/`oneOf`/`allOf`/`enum`/`not` (a root that is `type: object` and also has `anyOf` is allowed). With `--openai-strict`: `additionalProperties: false`, all properties required, depth ≤10, unsupported keywords. | [function calling](https://platform.openai.com/docs/guides/function-calling), [structured outputs](https://platform.openai.com/docs/guides/structured-outputs#supported-schemas), [`functions` maxItems 128](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create/) |
| `anthropic/*` | Name `^[a-zA-Z0-9_-]{1,128}$`. No numeric tool cap is published (`available_tools_limit_exceeded` has no number). The budget report adds an info advisory past 50 tools or ~10k tokens. | [tool use](https://docs.claude.com/en/docs/agents-and-tools/tool-use/implement-tool-use), [tool search](https://platform.claude.com/docs/en/agents-and-tools/tool-use/tool-search-tool) |
| `xai/*` | ≤1000 tools. Nullable root, empty `enum`/`anyOf`/`oneOf`/`allOf`, `false` property schemas, `additionalProperties: false`, array-form `items`, a root `anyOf`/`oneOf` branch that is not `type: object`, unsupported regex features (all HTTP 400). Info for keywords and formats xAI accepts but does not enforce. | [structured outputs](https://docs.x.ai/docs/guides/structured-outputs), [function calling](https://docs.x.ai/docs/guides/function-calling) |
| `gemini/*` | ≤128 declarations. Name `^[A-Za-z_][A-Za-z0-9_.-]{0,63}$`. Schema subset: anything outside `type`, `nullable`, `required`, `format`, `description`, `properties`, `items`, `enum`, `anyOf`, `$ref`, `$defs` (`ref`/`defs` without `$` on GenerateContent). `type` is a single value, `enum` values are strings, refs must be a direct child of `defs`, nesting depth ≤32. `title` / `default` / `property_ordering` are warnings. | [function calling](https://docs.cloud.google.com/gemini/platform/models/tools/function-calling), [reference](https://docs.cloud.google.com/gemini-enterprise-agent-platform/reference/models/function-calling) |
| `security/*` | Hidden/bidi Unicode, prompt-style tags, override phrases, sensitive paths, long base64/hex blobs, instructions about other tools. | [Invariant Labs: tool poisoning](https://invariantlabs.ai/blog/mcp-security-notification-tool-poisoning-attacks) |
| `client/*` | A config server failed to start, or a `${...}` input was left unresolved. | — |

`xai/additional-properties-false` follows the tool-calling 400 quoted in [opencode#23704](https://github.com/anomalyco/opencode/issues/23704) and [vercel/ai#14678](https://github.com/vercel/ai/issues/14678): `property schema 'false' is not supported`. The structured-outputs page checked the same day also uses `additionalProperties: false` in its own examples. If the endpoint you call accepts it, pass `--ignore xai/additional-properties-false`. OpenAI strict mode requires that keyword, so one schema cannot be strict-clean for both.

`xai/root-union-branch` is the 400 quoted in [atomic#8041](https://github.com/bastani-inc/atomic/issues/8041): a root `anyOf`/`oneOf` whose branch does not declare `type: object`. v0.1.0 flagged that same schema as `openai/root-combinator`. OpenAI accepts it; that finding was a false positive and is gone. A root that *is* a union, with no `type: object`, is still `openai/root-combinator`.

`xai/unverified-keyword` is the claim in [openclaw#32080](https://github.com/openclaw/openclaw/pull/32080) that `minLength`, `maxLength`, `minItems`, `maxItems`, `minContains`, and `maxContains` caused a generic HTTP 502. The structured-outputs page checked 2026-12-15 lists the first four as enforced and the last two as accepted but not enforced (those two still produce `xai/keyword-not-enforced` at info). The 502 quote does not name a keyword, so the extra warning is off unless `--include-unverified`.

Provider rules have not all been checked against live APIs. Providers change their rules, so please open an issue if one is out of date. The security checks are heuristics: a finding means a human should read that text, not that it is malicious.

## How it compares

Other MCP linters exist, among them [mcpconform](https://github.com/cejor6/mcpconform), [mcp-tool-schema-lint](https://github.com/vjymisal0/mcp-tool-schema-lint), [mcp-schema-shim](https://github.com/LeeGyeongPil/mcp-schema-shim), [mcpcheck-cli](https://github.com/randysalars/mcpcheck-cli) and [mcp-scan](https://github.com/invariantlabs-ai/mcp-scan) for security. mcppreflight differs in a few ways:

- It checks **xAI/Grok** and **Gemini** rules, and it budgets a whole client config against the published tool caps.
- Schema portability and poisoning heuristics run **in one pass**.
- The same checks are importable, so a gateway can run them before the model request.
- It can lint a live stdio or streamable-HTTP server without a separate dump step.
- It is a dependency-free Python package. Use whichever fits your stack.

## Built with Grok

The code, tests, CI and this README were written by the Grok Build agent (Grok Bot) and directed and reviewed by Dany M ([@danyiimp](https://github.com/danyiimp)). The agent read the provider docs linked above, wrote the rules and tests, and ran the linter against real servers (`server-everything`, `server-filesystem`, telegram-mcp) before 0.1.0. 0.2.0 adds the client budget, the Gemini subset, and the xAI cases quoted in the issues linked above. Bugs are ours. Please report them.

## Roadmap

- Publish to PyPI (`pipx install mcppreflight`) and move the Action to a `v0` tag.
- Anthropic strict tool-use limits (the published cap is 20 strict tools; this build does not know which tools are strict).
- `--fix` suggestions for OpenAI strict mode.

## Development

```sh
uv venv && uv pip install -e ".[dev]"
pytest -q && ruff check . && ruff format --check .
```

## License

MIT
