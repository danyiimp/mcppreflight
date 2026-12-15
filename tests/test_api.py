from mcppreflight import lint_tools, tool_budget


def test_lint_tools_is_the_pre_request_call():
    findings = lint_tools(
        [{"name": "files.read", "description": "Read a file.", "inputSchema": {"type": "object"}}],
        providers=["openai", "gemini"],
    )
    rules = {f.rule for f in findings}
    assert "openai/name-pattern" in rules
    assert "gemini/name-pattern" not in rules


def test_tool_budget_is_importable():
    report = tool_budget(
        [("only", [{"name": "t", "description": "d", "inputSchema": {"type": "object"}}])],
        providers=["openai"],
    )
    assert report.tools == 1 and report.limits[0].over_by == 0
