import json

from mcppreflight.lint import lint
from mcppreflight.loader import load_tools


def rules(findings):
    return {f.rule for f in findings}


def one(schema, name="lookup"):
    return load_tools(json.dumps([{"name": name, "description": "Look up a record.", "inputSchema": schema}]))


def test_supported_subset_is_not_flagged():
    # anyOf and $ref/$defs are in the supported list as of 2026-12-15.
    schema = {
        "type": "object",
        "properties": {
            "name": {"$ref": "#/$defs/name"},
            "kind": {"anyOf": [{"type": "string"}, {"type": "integer"}]},
        },
        "required": ["name"],
        "$defs": {"name": {"type": "string", "nullable": True, "format": "email"}},
    }
    findings = lint(one(schema), ("gemini",))
    assert "gemini/unsupported-keyword" not in rules(findings)
    assert "gemini/ref-target" not in rules(findings)
    assert findings == []


def test_additional_properties_and_oneof_are_rejected():
    schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {"mode": {"oneOf": [{"type": "string"}, {"const": "a"}]}},
    }
    got = rules(lint(one(schema), ("gemini",)))
    assert "gemini/unsupported-keyword" in got
    findings = lint(one(schema), ("gemini",))
    paths = {f.path for f in findings if f.rule == "gemini/unsupported-keyword"}
    assert "/additionalProperties" in paths
    assert any(p.endswith("/oneOf") or p.endswith("/const") for p in paths)


def test_type_array_and_enum_must_be_strings():
    schema = {
        "type": "object",
        "properties": {
            "units": {"type": ["string", "null"], "enum": ["c", "f", None]},
        },
    }
    got = rules(lint(one(schema), ("gemini",)))
    assert {"gemini/type-array", "gemini/enum-type"} <= got


def test_name_allows_dots_and_caps_at_64():
    ok = one({"type": "object"}, name="files.read")
    assert "gemini/name-pattern" not in rules(lint(ok, ("gemini",)))
    assert "openai/name-pattern" in rules(lint(ok, ("openai",)))
    long = one({"type": "object"}, name="a" * 65)
    assert "gemini/name-pattern" in rules(lint(long, ("gemini",)))
    assert "gemini/name-pattern" not in rules(lint(one({"type": "object"}, name="a" * 64), ("gemini",)))
    assert "gemini/name-pattern" in rules(lint(one({"type": "object"}, name="1bad"), ("gemini",)))


def test_tool_count_limit_is_128():
    def tools(n):
        return load_tools(
            json.dumps([{"name": f"t{i}", "description": "d", "inputSchema": {"type": "object"}} for i in range(n)])
        )

    assert "gemini/too-many-tools" not in rules(lint(tools(128), ("gemini",)))
    assert "gemini/too-many-tools" in rules(lint(tools(129), ("gemini",)))


def test_external_and_indirect_refs():
    external = one({"type": "object", "properties": {"a": {"$ref": "https://example.com/s.json"}}})
    assert "gemini/ref-target" in rules(lint(external, ("gemini",)))
    indirect = one({"type": "object", "properties": {"a": {"$ref": "#/properties/a"}}})
    assert "gemini/ref-target" in rules(lint(indirect, ("gemini",)))


def test_schema_depth_limit():
    def nest(n):
        schema = {"type": "object", "properties": {}}
        cur = schema
        for _ in range(n - 1):
            child = {"type": "object", "properties": {}}
            cur["properties"]["n"] = child
            cur = child
        return schema

    assert "gemini/schema-depth" not in rules(lint(one(nest(32)), ("gemini",)))
    assert "gemini/schema-depth" in rules(lint(one(nest(33)), ("gemini",)))


def test_title_and_default_are_warnings():
    schema = {"type": "object", "title": "Query", "properties": {"q": {"type": "string", "default": ""}}}
    findings = lint(one(schema), ("gemini",))
    warns = [f for f in findings if f.rule == "gemini/unsupported-keyword"]
    assert warns and all(f.severity == "warning" for f in warns)
