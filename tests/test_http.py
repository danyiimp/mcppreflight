import json
import sys
from pathlib import Path

from mcppreflight.cli import main
from mcppreflight.remote import fetch_tools_http
from tests.http_server import serve

HERE = Path(__file__).parent


def test_streamable_http_paginates_and_sends_the_session():
    with serve("json") as url:
        res = fetch_tools_http(url, timeout=5)
    assert res.server_info["name"] == "web"
    assert [t["name"] for t in res.tools] == ["remote_a", "remote_b"]


def test_streamable_http_accepts_an_sse_body():
    with serve("sse-body") as url:
        res = fetch_tools_http(url, timeout=5)
    assert [t["name"] for t in res.tools] == ["remote_a", "remote_b"]


def test_legacy_sse_and_fallback_from_405():
    with serve("legacy") as url:
        res = fetch_tools_http(url + "/sse", timeout=5, transport="sse")
    assert [t["name"] for t in res.tools] == ["sse_tool"]
    with serve("fallback") as url:
        res = fetch_tools_http(url, timeout=5)
    assert res.server_info["name"] == "sse"
    assert [t["name"] for t in res.tools] == ["sse_tool"]


def test_config_launches_stdio_and_http(tmp_path, capsys):
    with serve("json") as url:
        cfg = {
            "mcpServers": {
                "fake": {"command": sys.executable, "args": [str(HERE / "fake_server.py")]},
                "web": {"url": url},
                "skip": {"command": "nope", "disabled": True},
            }
        }
        path = tmp_path / "mcp.json"
        path.write_text(json.dumps(cfg), encoding="utf-8")
        code = main(["--config", str(path), "--format", "json", "--providers", "openai"])
        data = json.loads(capsys.readouterr().out)
    assert code == 1  # fake server's bad.name
    assert data["tools"] == 4
    assert {s["name"] for s in data["budget"]["servers"]} == {"fake", "web"}
    assert data["budget"]["providers"][0]["max_tools"] == 128
    rules = {f["rule"] for f in data["findings"]}
    assert "openai/name-pattern" in rules
    assert any(f["tool"] == "fake/bad.name" for f in data["findings"])
