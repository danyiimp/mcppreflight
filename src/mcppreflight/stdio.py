"""Minimal MCP stdio client: initialize, then page through tools/list."""

from __future__ import annotations

import json
import queue
import subprocess
import threading
import time

from . import __version__

PROTOCOL_VERSION = "2025-06-18"


class StdioError(Exception):
    pass


class StdioResult:
    def __init__(self, tools: list, server_info: dict, noise_lines: list[str]):
        self.tools = tools
        self.server_info = server_info
        self.noise_lines = noise_lines  # non-JSON-RPC lines the server printed on stdout


def fetch_tools(cmd: list[str], timeout: float = 30.0, env: dict | None = None) -> StdioResult:
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            bufsize=1,
            env=env,
        )
    except OSError as exc:
        raise StdioError(f"cannot start server {cmd[0]!r}: {exc}") from exc

    lines: queue.Queue = queue.Queue()

    def reader() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=reader, daemon=True).start()
    noise: list[str] = []
    deadline = time.monotonic() + timeout

    def send(msg: dict) -> None:
        assert proc.stdin is not None
        try:
            proc.stdin.write(json.dumps(msg) + "\n")
            proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise StdioError(f"server closed stdin: {exc}") from exc

    def wait_for(msg_id: int) -> dict:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise StdioError(f"timed out after {timeout:.0f}s waiting for the server")
            try:
                line = lines.get(timeout=remaining)
            except queue.Empty:
                continue
            if line is None:
                raise StdioError(f"server exited (code {proc.poll()}) before answering")
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                noise.append(line[:200])
                continue
            if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
                noise.append(line[:200])
                continue
            if msg.get("id") == msg_id and ("result" in msg or "error" in msg):
                if "error" in msg:
                    raise StdioError(f"server returned error: {msg['error']}")
                return msg["result"]

    try:
        send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "mcppreflight", "version": __version__},
                },
            }
        )
        init = wait_for(1)
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        tools: list = []
        cursor = None
        msg_id = 2
        while True:
            params = {"cursor": cursor} if cursor else {}
            send({"jsonrpc": "2.0", "id": msg_id, "method": "tools/list", "params": params})
            page = wait_for(msg_id)
            tools.extend(page.get("tools") or [])
            cursor = page.get("nextCursor")
            msg_id += 1
            if not cursor or msg_id > 1000:
                break
        return StdioResult(tools, init.get("serverInfo") or {}, noise)
    finally:
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
