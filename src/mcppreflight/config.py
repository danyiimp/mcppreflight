"""Read the MCP client configs people actually have.

Shapes, all of which show up in the wild:

- Claude Desktop and Cursor: ``{"mcpServers": {"name": {...}}}``
  (``claude_desktop_config.json``, ``~/.cursor/mcp.json``, project ``.cursor/mcp.json``)
- VS Code: ``{"servers": {"name": {...}}}`` in ``.vscode/mcp.json``, sometimes
  under ``{"mcp": {"servers": {...}}}`` in user settings
- One server object at the top level (``command`` or ``url``)

A server with ``command`` is stdio. A server with ``url`` is streamable HTTP
unless ``type`` / ``transport`` is ``sse``. VS Code uses ``"type": "http"`` for
streamable HTTP. ``disabled: true`` servers are kept and skipped at launch.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

_PLACEHOLDER = re.compile(r"\$\{[^}]+\}")
_HTTP = {"http", "streamable-http", "streamablehttp"}
_SSE = {"sse", "http+sse"}


class ConfigError(Exception):
    pass


@dataclass
class ServerSpec:
    name: str
    transport: str  # "stdio", "http", or "sse"
    command: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    disabled: bool = False

    def has_placeholder(self) -> bool:
        parts = [self.url, *self.command, *self.env.values(), *self.headers.values()]
        return any(_PLACEHOLDER.search(p) for p in parts)


def load_client_config(text: str) -> list[ServerSpec]:
    """Parse a client config document. Comments and trailing commas are allowed."""
    try:
        data = json.loads(_strip_jsonc(text))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError("config must be a JSON object")
    servers = _servers_object(data)
    out = []
    for name, entry in servers.items():
        if not isinstance(entry, dict):
            raise ConfigError(f"server {name!r} must be an object")
        out.append(_server(str(name), entry))
    return out


def _servers_object(data: dict) -> dict:
    for key in ("mcpServers", "servers"):
        if isinstance(data.get(key), dict):
            return data[key]
    mcp = data.get("mcp")
    if isinstance(mcp, dict) and isinstance(mcp.get("servers"), dict):
        return mcp["servers"]
    if any(k in data for k in ("command", "url", "args")):
        return {"server": data}
    raise ConfigError("expected mcpServers, servers, or mcp.servers (Claude Desktop, Cursor, or VS Code)")


def _server(name: str, entry: dict) -> ServerSpec:
    transport = _transport(entry)
    command = _command(entry) if transport == "stdio" else ()
    url = str(entry.get("url") or "") if transport != "stdio" else ""
    if transport == "stdio" and not command:
        raise ConfigError(f"server {name!r} has no command")
    if transport != "stdio" and not url:
        raise ConfigError(f"server {name!r} has no url")
    disabled = entry.get("disabled") is True or entry.get("enabled") is False
    return ServerSpec(
        name=name,
        transport=transport,
        command=command,
        env=_string_map(entry.get("env"), f"server {name!r} env"),
        url=url,
        headers=_headers(entry.get("headers"), name),
        disabled=disabled,
    )


def _transport(entry: dict) -> str:
    kind = str(entry.get("type") or entry.get("transport") or "").strip().lower().replace("_", "-")
    if kind in _HTTP:
        return "http"
    if kind in _SSE:
        return "sse"
    if kind == "stdio":
        return "stdio"
    if kind == "":
        if entry.get("url") and not entry.get("command"):
            return "http"
        return "stdio"
    raise ConfigError(f"unknown transport {kind!r}")


def _command(entry: dict) -> tuple[str, ...]:
    cmd = entry.get("command")
    args = entry.get("args") or []
    if not isinstance(args, list):
        raise ConfigError("args must be a list")
    if isinstance(cmd, list):
        return tuple(str(p) for p in cmd)
    if isinstance(cmd, str) and cmd:
        return (cmd, *(str(a) for a in args))
    return ()


def _headers(value: object, name: str) -> dict[str, str]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return {str(k): str(v) for k, v in value.items()}
    if isinstance(value, list):
        out = {}
        for item in value:
            if isinstance(item, dict) and (item.get("name") or item.get("key")):
                key = item.get("name") or item.get("key")
                out[str(key)] = str(item.get("value") or "")
            elif isinstance(item, str) and ":" in item:
                key, val = item.split(":", 1)
                out[key.strip()] = val.strip()
            else:
                raise ConfigError(f"server {name!r} has a header that is not 'Name: value' or {{name, value}}")
        return out
    raise ConfigError(f"server {name!r} headers must be an object")


def _string_map(value: object, what: str) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"{what} must be an object")
    return {str(k): str(v) for k, v in value.items()}


def _strip_jsonc(text: str) -> str:
    """Drop // and /* */ comments outside strings, then trailing commas."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_str = False
    esc = False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i = min(i + 2, n)
            continue
        out.append(c)
        i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))
