"""Tiny stdio MCP server used by the tests (two pages of tools, one stray print)."""

import json
import sys

PAGES = {
    None: (
        {
            "tools": [
                {
                    "name": "echo",
                    "description": "Echo text back.",
                    "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}},
                }
            ],
            "nextCursor": "p2",
        }
    ),
    "p2": ({"tools": [{"name": "bad.name", "description": "Has a dot.", "inputSchema": {"type": "object"}}]}),
}

print("server starting...")  # stdout pollution on purpose
sys.stdout.flush()
for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    if msg["method"] == "initialize":
        result = {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "fake", "version": "0"},
        }
    elif msg["method"] == "tools/list":
        result = PAGES[(msg.get("params") or {}).get("cursor")]
    else:
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "nope"}}))
        sys.stdout.flush()
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}))
    sys.stdout.flush()
