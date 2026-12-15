import json

from mcppreflight.budget import tool_budget
from mcppreflight.loader import load_tools


def tools(n, description="d"):
    return load_tools(
        json.dumps([{"name": f"t{i}", "description": description, "inputSchema": {"type": "object"}} for i in range(n)])
    )


def limits(report):
    return {lim.provider: lim for lim in report.limits}


def test_trim_largest_server_first():
    report = tool_budget([("small", tools(10)), ("big", tools(100)), ("mid", tools(30))], providers=["openai"])
    lim = limits(report)["openai"]
    assert lim.tools == 140 and lim.over_by == 12 and lim.trim == ("big",)
    assert lim.verified is True and lim.max_tools == 128


def test_trim_keeps_going_until_the_request_fits():
    report = tool_budget([("a", tools(90)), ("b", tools(80)), ("c", tools(50))], providers=["openai", "gemini"])
    assert limits(report)["openai"].trim == ("a", "b")
    assert limits(report)["gemini"].trim == ("a", "b")


def test_one_server_over_the_limit_is_named():
    report = tool_budget([("huge", tools(200)), ("tiny", tools(2))], providers=["openai"])
    finding = report.findings[0]
    assert finding.rule == "openai/too-many-tools"
    assert "huge (200 tools, over the limit on its own)" in finding.message


def test_xai_cap_is_1000_and_anthropic_has_no_hard_cap():
    report = tool_budget([("s", tools(200))], providers=["xai", "anthropic"])
    assert limits(report)["xai"].over_by == 0 and limits(report)["xai"].max_tools == 1000
    anth = limits(report)["anthropic"]
    assert anth.max_tools is None and anth.verified is False and anth.over_by == 0
    assert any(f.rule == "anthropic/tool-budget-advisory" for f in report.findings)


def test_anthropic_advisory_stays_quiet_for_a_small_set():
    report = tool_budget([("s", tools(3))], providers=["anthropic"])
    assert report.findings == []


def test_token_advisory_uses_the_documented_10k_line():
    report = tool_budget([("s", tools(1, description="x" * 50000))], providers=["anthropic"])
    assert report.estimated_tokens > 10_000
    assert any(f.rule == "anthropic/tool-budget-advisory" for f in report.findings)
