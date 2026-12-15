# Changelog

## 0.2.0 (2026-12-15)

Not tagged and not published to PyPI. v0.1.0 remains the only git tag.

- Client tool budget. `--config` reads a Claude Desktop, Cursor, or VS Code MCP config, launches each enabled server over stdio or HTTP (streamable HTTP, with the older SSE transport when the server is that generation), and reports the combined tool count and approximate token size. Verified caps: OpenAI 128, Gemini 128, xAI 1,000. Anthropic publishes no numeric cap; past 50 tools or about 10,000 tokens the report adds an info advisory. Over a cap, the largest servers are listed to trim.
- Gemini function-declaration profile. The supported subset is `type`, `nullable`, `required`, `format`, `description`, `properties`, `items`, `enum`, `anyOf`, `$ref`, and `$defs` (checked 2026-12-15). `anyOf` and `$ref` are supported. Other keywords are findings. Names, type arrays, non-string enums, ref targets, and nesting depth are checked. `title`, `default`, and `property_ordering` are warnings because the guide's own example emits them.
- xAI, from the quoted errors: a root `anyOf`/`oneOf` branch that is not `type: object` is `xai/root-union-branch` ([atomic#8041](https://github.com/bastani-inc/atomic/issues/8041)); `additionalProperties: false` is `xai/additional-properties-false` ([opencode#23704](https://github.com/anomalyco/opencode/issues/23704), [vercel/ai#14678](https://github.com/vercel/ai/issues/14678)); the tool cap is 1,000. [openclaw#32080](https://github.com/openclaw/openclaw/pull/32080) blamed `minLength` / `maxLength` / `minItems` / `maxItems` / `minContains` / `maxContains` for a generic HTTP 502. The current structured-outputs page does not say that, so `xai/unverified-keyword` is off unless `--include-unverified`.
- OpenAI no longer flags `anyOf` on a root that is `type: object`. That was a false positive on the atomic#8041 schema. A root that is itself a union is still rejected.
- Importable API: `lint_tools`, `tool_budget`, `load_client_config`, `audit_config`.
- `--url` and `--header` for one remote server.

## 0.1.0 (2026-12-15)

First release.

- CLI: lint a tools JSON file, stdin, or a live stdio MCP server (with `tools/list` pagination).
- Rules: MCP core, OpenAI (incl. `--openai-strict`), Anthropic, xAI/Grok, tool-poisoning heuristics.
- Output: text, JSON, GitHub annotations, SARIF.
- Composite GitHub Action.
