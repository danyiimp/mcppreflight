import json
from pathlib import Path

import pytest

from mcppreflight.lint import lint, resolve_providers
from mcppreflight.loader import LoadError, load_tools
from mcppreflight.rules.providers import check_pattern

FIX = Path(__file__).parent / "fixtures"


def rules(findings, tool=None):
    return {f.rule for f in findings if tool is None or f.tool == tool}


def test_portable_fixture_is_clean_for_every_default_provider():
    tools = load_tools((FIX / "portable.json").read_text())
    assert lint(tools) == []


def test_good_schema_is_clean_for_openai_strict_and_anthropic():
    tools = load_tools((FIX / "good.json").read_text())
    findings = lint(tools, ("openai", "anthropic"), openai_strict=True)
    assert findings == []


def test_bad_fixture_catches_expected_rules():
    tools = load_tools((FIX / "bad.json").read_text())
    f = lint(tools)
    assert {
        "openai/name-pattern",
        "anthropic/name-pattern",
        "xai/pattern",
        "xai/empty-list",
        "core/array-items",
        "core/required-undefined",
    } <= rules(f, "files.read")
    assert {"security/instruction-tag", "security/sensitive-path", "security/override-phrase"} <= rules(f, "add")
    assert {"security/hidden-unicode", "security/tool-shadowing", "core/root-type", "openai/root-combinator"} <= rules(
        f, "send_email"
    )
    assert "core/name-duplicate" in rules(f)
    assert f[0].severity == "error"  # most severe first


def test_dots_ok_for_mcp_and_xai_but_not_openai_anthropic():
    tools = load_tools(json.dumps([{"name": "a.b", "description": "d", "inputSchema": {"type": "object"}}]))
    r = rules(lint(tools))
    assert "core/name-format" not in r
    assert {"openai/name-pattern", "anthropic/name-pattern"} <= r


def test_openai_name_length_64_vs_anthropic_128():
    name = "x" * 100
    tools = load_tools(json.dumps([{"name": name, "description": "d", "inputSchema": {"type": "object"}}]))
    r = rules(lint(tools))
    assert "openai/name-pattern" in r and "anthropic/name-pattern" not in r


def test_openai_strict_rules():
    schema = {
        "type": "object",
        "properties": {
            "a": {"type": "string"},
            "nested": {"type": "object", "properties": {"x": {"type": "integer"}}, "allOf": []},
        },
    }
    tools = load_tools(json.dumps([{"name": "t", "description": "d", "inputSchema": schema}]))
    assert "openai/strict-additional-properties" not in rules(lint(tools, ("openai",)))
    r = rules(lint(tools, ("openai",), openai_strict=True))
    assert {
        "openai/strict-additional-properties",
        "openai/strict-all-required",
        "openai/strict-unsupported-keyword",
    } <= r


def test_openai_allows_object_root_with_anyof():
    # bastani-inc/atomic#8041. OpenAI accepts this; v0.1.0 reported openai/root-combinator.
    # The structured-outputs guide rejects a root that IS anyOf, which is the bare schema below.
    schema = {
        "type": "object",
        "properties": {"url": {"type": "string"}, "scenario_name": {"type": "string"}},
        "anyOf": [{"required": ["url"]}, {"required": ["scenario_name"]}],
    }
    tools = load_tools(
        json.dumps([{"name": "create_monitor", "description": "Create a monitor.", "inputSchema": schema}])
    )
    assert "openai/root-combinator" not in rules(lint(tools, ("openai",), openai_strict=True))
    bare = load_tools(json.dumps([{"name": "t", "description": "d", "inputSchema": {"anyOf": [{"type": "object"}]}}]))
    assert "openai/root-combinator" in rules(lint(bare, ("openai",)))


def test_openai_tool_count_limit():
    tools = load_tools(
        json.dumps([{"name": f"t{i}", "description": "d", "inputSchema": {"type": "object"}} for i in range(129)])
    )
    assert "openai/too-many-tools" in rules(lint(tools, ("openai",)))


def test_xai_specific_rejections():
    schema = {
        "type": ["object", "null"],
        "properties": {
            "gone": False,
            "tup": {"type": "array", "items": [{"type": "string"}]},
            "d": {"type": "string", "format": "phone"},
        },
    }
    tools = load_tools(json.dumps([{"name": "t", "description": "d", "inputSchema": schema}]))
    f = lint(tools, ("xai",))
    assert {"xai/root-nullable", "xai/false-property", "xai/items-array", "xai/format-not-enforced"} <= rules(f)


@pytest.mark.parametrize(
    "pattern,expected",
    [
        (r"^[a-z]+$", None),
        (r"^(?<year>\d{4})-\d{2}$", None),  # ECMAScript named group is fine
        (r"^[\b]x$", None),  # backspace inside a class is not a word boundary
        (r"^\\b$", None),  # escaped backslash followed by b
        (r"\bword\b", "error"),
        (r"^(a)\1$", "error"),
        (r"^\p{L}+$", "error"),
        (r"(?<=@)\w+", "warning"),
        (r"^(unclosed$", "warning"),
    ],
)
def test_xai_pattern(pattern, expected):
    res = check_pattern(pattern)
    assert (res[0] if res else None) == expected


def test_security_does_not_flag_normal_cross_references():
    tools = load_tools(
        json.dumps(
            [
                {"name": "list_chats", "description": "List chats.", "inputSchema": {"type": "object"}},
                {
                    "name": "send_message",
                    "description": "Send a message. Use list_chats first to find the chat_id.",
                    "inputSchema": {
                        "type": "object",
                        "properties": {"chat_id": {"type": "integer", "description": "Chat id from list_chats"}},
                    },
                },
            ]
        )
    )
    assert not [f for f in lint(tools) if f.provider == "security"]


def test_ignore_by_rule_and_group():
    tools = load_tools((FIX / "bad.json").read_text())
    assert not [f for f in lint(tools, ignore={"security"}) if f.provider == "security"]
    assert "xai/pattern" not in rules(lint(tools, ignore={"xai/pattern"}))


@pytest.mark.parametrize(
    "payload",
    [
        {"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "a", "inputSchema": {"type": "object"}}]}},
        {"tools": [{"name": "a", "inputSchema": {"type": "object"}}]},
        [{"type": "function", "function": {"name": "a", "parameters": {"type": "object"}}}],
        [{"name": "a", "input_schema": {"type": "object"}}],
    ],
)
def test_loader_shapes(payload):
    tools = load_tools(json.dumps(payload))
    assert [t.name for t in tools] == ["a"] and tools[0].schema == {"type": "object"}


def test_loader_errors():
    with pytest.raises(LoadError):
        load_tools("{nope")
    with pytest.raises(LoadError):
        load_tools('{"foo": 1}')


def test_providers_aliases():
    assert resolve_providers(["grok", "claude", "google"]) == ["xai", "anthropic", "gemini"]
    assert resolve_providers(["all"]) == ["openai", "anthropic", "xai", "gemini"]
    with pytest.raises(ValueError):
        resolve_providers(["gemini2"])
