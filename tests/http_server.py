"""In-process MCP HTTP servers for the transport tests."""

from __future__ import annotations

import json
import queue
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_PAGES = {
    None: {
        "tools": [{"name": "remote_a", "description": "A.", "inputSchema": {"type": "object"}}],
        "nextCursor": "p2",
    },
    "p2": {"tools": [{"name": "remote_b", "description": "B.", "inputSchema": {"type": "object"}}]},
}


def _handler(mode: str):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            return

        def do_GET(self):
            if mode not in ("legacy", "fallback"):
                self.send_error(404)
                return
            box = self.server.queue
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(b"event: endpoint\ndata: /messages?session=s1\n\n")
            self.wfile.flush()
            while not self.server.closing:
                try:
                    item = box.get(timeout=0.1)
                except queue.Empty:
                    continue
                if item is None:
                    break
                self.wfile.write(item)
                self.wfile.flush()

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            body = json.loads(raw.decode() or "{}")
            if mode == "fallback" and not self.path.startswith("/messages"):
                self.send_response(405)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if mode in ("legacy", "fallback"):
                self._legacy(body)
                return
            self._streamable(body)

        def _streamable(self, body):
            method = body.get("method")
            msg_id = body.get("id")
            if method == "initialize":
                self._send(
                    200,
                    {
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "result": {
                            "protocolVersion": "2025-06-18",
                            "capabilities": {"tools": {}},
                            "serverInfo": {"name": "web", "version": "0"},
                        },
                    },
                    {"Mcp-Session-Id": "sess-1"},
                    sse=mode == "sse-body",
                )
                return
            if method == "notifications/initialized":
                self._empty(202)
                return
            if self.headers.get("Mcp-Session-Id") != "sess-1":
                self._send(400, {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32000, "message": "no session"}})
                return
            cursor = (body.get("params") or {}).get("cursor")
            self._send(200, {"jsonrpc": "2.0", "id": msg_id, "result": _PAGES.get(cursor) or _PAGES[None]})

        def _legacy(self, body):
            if "id" not in body:
                self._empty(202)
                return
            method = body.get("method")
            if method == "initialize":
                result = {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "sse", "version": "0"},
                }
            elif method == "tools/list":
                result = {"tools": [{"name": "sse_tool", "description": "S.", "inputSchema": {"type": "object"}}]}
            else:
                self._empty(202)
                return
            payload = json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": result})
            self.server.queue.put(f"event: message\ndata: {payload}\n\n".encode())
            self._empty(202)

        def _send(self, status, payload, extra=None, sse=False):
            if sse:
                encoded = f"event: message\ndata: {json.dumps(payload)}\n\n".encode()
                ctype = "text/event-stream"
            else:
                encoded = json.dumps(payload).encode()
                ctype = "application/json"
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(encoded)))
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(encoded)

        def _empty(self, status):
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.end_headers()

    return Handler


@contextmanager
def serve(mode="json"):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _handler(mode))
    httpd.queue = queue.Queue()
    httpd.closing = False
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    host, port = httpd.server_address
    try:
        yield f"http://{host}:{port}"
    finally:
        httpd.closing = True
        httpd.queue.put(None)
        httpd.shutdown()
        httpd.server_close()
