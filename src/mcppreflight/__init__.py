"""mcppreflight: lint MCP tool definitions before an LLM provider rejects them.

Gateways call :func:`lint_tools` on the definitions they are about to send, and
:func:`tool_budget` when those definitions come from several servers.
:func:`audit_config` reads a Claude Desktop, Cursor, or VS Code MCP config and
does both.
"""

__version__ = "0.2.0"

from .api import audit_config, lint_tools
from .budget import tool_budget
from .config import load_client_config
from .model import Finding, Tool

__all__ = [
    "Finding",
    "Tool",
    "audit_config",
    "lint_tools",
    "load_client_config",
    "tool_budget",
]
