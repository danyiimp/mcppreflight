import json

import pytest

from mcppreflight.config import ConfigError, load_client_config


def test_claude_and_cursor_mcp_servers():
    specs = load_client_config(
        json.dumps(
            {
                "mcpServers": {
                    "fs": {"command": "npx", "args": ["-y", "server-filesystem", "/tmp"], "env": {"A": "1"}},
                    "remote": {"url": "https://example.com/mcp", "headers": {"Authorization": "Bearer t"}},
                    "off": {"command": "nope", "disabled": True},
                }
            }
        )
    )
    by = {s.name: s for s in specs}
    assert by["fs"].transport == "stdio" and by["fs"].command == ("npx", "-y", "server-filesystem", "/tmp")
    assert by["fs"].env == {"A": "1"}
    assert by["remote"].transport == "http" and by["remote"].url == "https://example.com/mcp"
    assert by["remote"].headers["Authorization"] == "Bearer t"
    assert by["off"].disabled is True


def test_vscode_servers_and_sse_type():
    text = """
    {
      // VS Code allows comments
      "servers": {
        "local": {"type": "stdio", "command": "node", "args": ["srv.js"],},
        "live": {"type": "http", "url": "http://127.0.0.1:9/mcp", "headers": [{"name": "X-Test", "value": "1"}]},
        "old": {"transport": "sse", "url": "http://127.0.0.1:9/sse"}
      }
    }
    """
    specs = load_client_config(text)
    by = {s.name: s for s in specs}
    assert by["local"].command == ("node", "srv.js")
    assert by["live"].transport == "http" and by["live"].headers == {"X-Test": "1"}
    assert by["old"].transport == "sse"


def test_vscode_user_settings_shape_and_single_server():
    nested = load_client_config(json.dumps({"mcp": {"servers": {"a": {"command": "a"}}}}))
    assert [s.name for s in nested] == ["a"]
    single = load_client_config(json.dumps({"url": "http://127.0.0.1:9/mcp"}))
    assert single[0].name == "server" and single[0].transport == "http"


def test_placeholder_and_errors():
    specs = load_client_config(json.dumps({"mcpServers": {"a": {"command": "npx", "args": ["${input:token}"]}}}))
    assert specs[0].has_placeholder()
    with pytest.raises(ConfigError):
        load_client_config("{nope")
    with pytest.raises(ConfigError):
        load_client_config(json.dumps({"mcpServers": {"a": {"type": "carrier-pigeon"}}}))
    with pytest.raises(ConfigError):
        load_client_config("{}")
