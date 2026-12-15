"""Streamable HTTP and legacy SSE MCP client, stdlib only.

Streamable HTTP (protocol 2025-06-18):
https://modelcontextprotocol.io/specification/2025-06-18/basic/transports

Every JSON-RPC message is its own POST. ``Accept`` lists ``application/json``
and ``text/event-stream``. A session id from the initialize response
(``Mcp-Session-Id``) is sent on later requests, and ``MCP-Protocol-Version``
after the version is negotiated. Notifications may return 202 with an empty body.
A request may be answered with one JSON object or an SSE stream.

If initialize comes back 404 or 405, fall back to the 2024-11-05 HTTP+SSE
transport: GET the URL, read the ``endpoint`` event, POST messages there, and
read responses off the SSE stream. The spec tells clients to do this so one
URL works for both generations of server.
"""

from __future__ import annotations

import json
import urllib.parse
from http.client import HTTPConnection, HTTPException, HTTPSConnection

from . import __version__
from .stdio import PROTOCOL_VERSION, StdioResult

_ACCEPT = "application/json, text/event-stream"


class RemoteError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def fetch_tools_http(
    url: str, headers: dict | None = None, timeout: float = 30.0, transport: str = "http"
) -> StdioResult:
    """``transport`` is ``http`` (streamable, with SSE fallback) or ``sse``."""
    user = {str(k): str(v) for k, v in (headers or {}).items()}
    if transport == "sse":
        return _fetch_sse(url, user, timeout)
    try:
        return _fetch_streamable(url, user, timeout)
    except RemoteError as exc:
        if transport == "http" and exc.status in (404, 405):
            return _fetch_sse(url, user, timeout)
        raise


def _fetch_streamable(url: str, headers: dict, timeout: float) -> StdioResult:
    session: str | None = None
    protocol: str | None = None

    def call(method: str, params: dict | None, msg_id: int | None, note: bool = False) -> dict:
        nonlocal session, protocol
        body: dict = {"jsonrpc": "2.0", "method": method}
        if not note:
            body["id"] = msg_id
        if params:
            body["params"] = params
        status, resp_headers, payload = _exchange(url, body, headers, timeout, session, protocol, _ACCEPT)
        if status in (404, 405) and method == "initialize":
            raise RemoteError(f"HTTP {status} from {url}", status=status)
        if status >= 400:
            raise RemoteError(f"HTTP {status} from {url}: {payload[:300]!r}", status=status)
        sid = resp_headers.get("mcp-session-id")
        if sid:
            session = sid
        if note:
            return {}
        msg = _message_from_body(resp_headers, payload)
        if not isinstance(msg, dict) or ("result" not in msg and "error" not in msg):
            raise RemoteError(f"no JSON-RPC response from {url} (HTTP {status})")
        if "error" in msg:
            raise RemoteError(f"server returned error: {msg['error']}")
        return msg.get("result") or {}

    init = call(
        "initialize",
        {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "mcppreflight", "version": __version__},
        },
        1,
    )
    protocol = init.get("protocolVersion") or PROTOCOL_VERSION
    call("notifications/initialized", {}, None, note=True)
    tools: list = []
    cursor = None
    msg_id = 2
    while True:
        params = {"cursor": cursor} if cursor else {}
        page = call("tools/list", params, msg_id)
        tools.extend(page.get("tools") or [])
        cursor = page.get("nextCursor")
        msg_id += 1
        if not cursor or msg_id > 1000:
            break
    _delete(url, headers, timeout, session, protocol)
    return StdioResult(tools, init.get("serverInfo") or {}, [])


def _fetch_sse(url: str, headers: dict, timeout: float) -> StdioResult:
    conn, path = _connect(url, timeout)
    try:
        conn.request("GET", path, headers=_mcp_headers(headers, "text/event-stream"))
        resp = conn.getresponse()
        if resp.status >= 400:
            body = resp.read(300)
            raise RemoteError(f"SSE GET failed with HTTP {resp.status}: {body!r}", status=resp.status)
        _event, data = _read_sse_event(resp)
        if not data.strip():
            raise RemoteError("SSE server did not send an endpoint event")
        endpoint = urllib.parse.urljoin(url, data.strip())

        def rpc(method: str, params: dict | None, msg_id: int | None, note: bool = False) -> dict:
            body: dict = {"jsonrpc": "2.0", "method": method}
            if not note:
                body["id"] = msg_id
            if params:
                body["params"] = params
            status, resp_headers, payload = _exchange(endpoint, body, headers, timeout, None, None, _ACCEPT)
            if status >= 400:
                raise RemoteError(f"HTTP {status} posting to {endpoint}: {payload[:300]!r}", status=status)
            if note:
                return {}
            inline = _message_from_body(resp_headers, payload)
            if isinstance(inline, dict) and inline.get("id") == msg_id:
                if "error" in inline:
                    raise RemoteError(f"server returned error: {inline['error']}")
                return inline.get("result") or {}
            while True:
                try:
                    _ev, chunk = _read_sse_event(resp)
                except TimeoutError as exc:
                    raise RemoteError(f"timed out after {timeout:.0f}s waiting for the SSE server") from exc
                if not chunk:
                    raise RemoteError("SSE stream closed before the server answered")
                msg = _json_obj(chunk)
                if isinstance(msg, dict) and msg.get("id") == msg_id:
                    if "error" in msg:
                        raise RemoteError(f"server returned error: {msg['error']}")
                    return msg.get("result") or {}

        init = rpc(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "mcppreflight", "version": __version__},
            },
            1,
        )
        rpc("notifications/initialized", {}, None, note=True)
        tools: list = []
        cursor = None
        msg_id = 2
        while True:
            params = {"cursor": cursor} if cursor else {}
            page = rpc("tools/list", params, msg_id)
            tools.extend(page.get("tools") or [])
            cursor = page.get("nextCursor")
            msg_id += 1
            if not cursor or msg_id > 1000:
                break
        return StdioResult(tools, init.get("serverInfo") or {}, [])
    finally:
        conn.close()


def _exchange(
    url: str,
    body: dict,
    headers: dict,
    timeout: float,
    session: str | None,
    protocol: str | None,
    accept: str,
) -> tuple[int, dict[str, str], bytes]:
    conn, path = _connect(url, timeout)
    try:
        data = json.dumps(body).encode()
        conn.request("POST", path, body=data, headers=_mcp_headers(headers, accept, session, protocol))
        resp = conn.getresponse()
        payload = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, resp_headers, payload
    except (HTTPException, OSError) as exc:
        raise RemoteError(f"request to {url} failed: {exc}") from exc
    finally:
        conn.close()


def _delete(url: str, headers: dict, timeout: float, session: str | None, protocol: str | None) -> None:
    if not session:
        return
    conn, path = _connect(url, timeout)
    try:
        conn.request("DELETE", path, headers=_mcp_headers(headers, _ACCEPT, session, protocol))
        resp = conn.getresponse()
        resp.read()
    except (HTTPException, OSError, RemoteError):
        return
    finally:
        conn.close()


def _connect(url: str, timeout: float) -> tuple[HTTPConnection, str]:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https"):
        raise RemoteError(f"unsupported URL scheme {parsed.scheme!r}")
    if not parsed.hostname:
        raise RemoteError(f"URL has no host: {url}")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if parsed.scheme == "https":
        conn: HTTPConnection = HTTPSConnection(parsed.hostname, port, timeout=timeout)
    else:
        conn = HTTPConnection(parsed.hostname, port, timeout=timeout)
    path = urllib.parse.urlunsplit(("", "", parsed.path or "/", parsed.query, ""))
    return conn, path


def _mcp_headers(user: dict, accept: str, session: str | None = None, protocol: str | None = None) -> dict[str, str]:
    headers = dict(user)
    headers["Accept"] = accept
    headers["Content-Type"] = "application/json"
    if session:
        headers["Mcp-Session-Id"] = session
    if protocol:
        headers["MCP-Protocol-Version"] = protocol
    return headers


def _message_from_body(headers: dict[str, str], payload: bytes) -> dict | None:
    text = payload.decode("utf-8", "replace").strip()
    if not text:
        return None
    ctype = headers.get("content-type", "")
    if "text/event-stream" in ctype or text.startswith(("event:", "data:")):
        for _event, data in _parse_sse_blob(text):
            msg = _json_obj(data)
            if isinstance(msg, dict) and ("result" in msg or "error" in msg):
                return msg
        return None
    return _json_obj(text)


def _json_obj(text: str) -> dict | None:
    try:
        msg = json.loads(text)
    except json.JSONDecodeError:
        return None
    return msg if isinstance(msg, dict) else None


def _parse_sse_blob(text: str) -> list[tuple[str, str]]:
    events = []
    event = "message"
    data: list[str] = []
    for line in text.splitlines():
        if line == "":
            if data:
                events.append((event, "\n".join(data)))
            event, data = "message", []
            continue
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
    if data:
        events.append((event, "\n".join(data)))
    return events


def _read_sse_event(resp) -> tuple[str, str]:
    event = "message"
    data: list[str] = []
    while True:
        raw = resp.fp.readline()
        if not raw:
            return event, "\n".join(data)
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if line == "":
            if data:
                return event, "\n".join(data)
            event = "message"
            continue
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
