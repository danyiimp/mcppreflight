"""Regression fixtures copied from real provider failures.

Each file is the schema shape quoted in that issue, not a dump of the whole server.
"""

import json
from pathlib import Path

from mcppreflight.lint import lint
from mcppreflight.loader import load_tools

FIX = Path(__file__).parent / "fixtures" / "issues"


def rules(findings, tool=None):
    return {f.rule for f in findings if tool is None or f.tool == tool}


def load(name):
    return load_tools((FIX / name).read_text())


def test_opencode_23704_additional_properties_false():
    findings = lint(load("opencode-23704.json"), ("xai",))
    hit = [f for f in findings if f.rule == "xai/additional-properties-false"]
    assert hit and all(f.severity == "error" for f in hit)
    assert any(f.path.endswith("/additionalProperties") for f in hit)
    assert "property schema 'false' is not supported" in hit[0].message
    # The same keyword is legal for OpenAI strict mode, which requires it.
    openai = rules(lint(load("opencode-23704.json"), ("openai",), openai_strict=True))
    assert "xai/additional-properties-false" not in openai
    assert "openai/strict-additional-properties" not in rules(
        lint(load("opencode-23704.json"), ("openai",), openai_strict=True)
    )


def test_vercel_ai_14678_additional_properties_false():
    findings = lint(load("vercel-ai-14678.json"), ("xai",))
    assert "xai/additional-properties-false" in rules(findings)
    assert any("property schema 'false' is not supported" in f.message for f in findings)


def test_openclaw_32080_keywords_follow_current_docs():
    """minLength/maxLength/minItems/maxItems are enforced on the current xAI page, so they
    are not findings. minContains/maxContains/contains are accepted but not enforced.
    The issue's 502 did not name a keyword; that claim is off unless include_unverified.
    """
    tools = load("openclaw-32080.json")
    findings = lint(tools, ("xai",))
    assert "xai/unverified-keyword" not in rules(findings)
    assert "xai/keyword-not-enforced" in rules(findings)
    enforced = {"minLength", "maxLength", "minItems", "maxItems"}
    assert not any(any(k in f.message for k in enforced) for f in findings)
    unverified = lint(tools, ("xai",), include_unverified=True)
    flagged = {f.message.split("'")[1] for f in unverified if f.rule == "xai/unverified-keyword"}
    # message is like: 'minLength' is unverified...
    assert {"minLength", "maxLength", "minItems", "maxItems", "minContains", "maxContains"} <= flagged
    assert all(f.severity == "warning" for f in unverified if f.rule == "xai/unverified-keyword")


def test_atomic_8041_root_union_and_openai_false_positive():
    tools = load("atomic-8041.json")
    xai = lint(tools, ("xai",))
    assert "xai/root-union-branch" in rules(xai)
    assert any("invalid_client_tool_schema" in f.message for f in xai)
    # Confirmed false positive: OpenAI accepts type:object plus anyOf. v0.1.0 flagged it.
    assert "openai/root-combinator" not in rules(lint(tools, ("openai",)))
    assert "openai/root-combinator" not in rules(lint(tools, ("openai",), openai_strict=True))

    fixed = json.loads((FIX / "atomic-8041.json").read_text())
    for branch in fixed["tools"][0]["inputSchema"]["anyOf"]:
        branch["type"] = "object"
    fixed_tools = load_tools(json.dumps(fixed))
    assert "xai/root-union-branch" not in rules(lint(fixed_tools, ("xai",)))


def test_xai_root_union_of_objects_is_allowed():
    # Function-calling guide: a root anyOf works when every branch is an object.
    schema = {
        "anyOf": [
            {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]},
            {"type": "object", "properties": {"b": {"type": "string"}}, "required": ["b"]},
        ]
    }
    tools = load_tools(json.dumps([{"name": "send", "description": "Send.", "inputSchema": schema}]))
    assert "xai/root-union-branch" not in rules(lint(tools, ("xai",)))
    # That root IS a union, which OpenAI structured outputs rejects.
    assert "openai/root-combinator" in rules(lint(tools, ("openai",)))


def test_xai_nested_anyof_is_not_the_root_rule():
    schema = {
        "type": "object",
        "properties": {"mode": {"anyOf": [{"required": ["url"]}, {"required": ["name"]}]}},
    }
    tools = load_tools(json.dumps([{"name": "t", "description": "d", "inputSchema": schema}]))
    assert "xai/root-union-branch" not in rules(lint(tools, ("xai",)))


def test_xai_ref_branch_is_not_flagged():
    schema = {
        "type": "object",
        "anyOf": [{"$ref": "#/$defs/ByUrl"}, {"type": "object", "required": ["name"]}],
        "$defs": {"ByUrl": {"type": "object", "required": ["url"]}},
    }
    tools = load_tools(json.dumps([{"name": "t", "description": "d", "inputSchema": schema}]))
    assert "xai/root-union-branch" not in rules(lint(tools, ("xai",)))
