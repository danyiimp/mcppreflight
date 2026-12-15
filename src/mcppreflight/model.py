from __future__ import annotations

from dataclasses import asdict, dataclass, field

SEVERITIES = ("info", "warning", "error")


def severity_rank(severity: str) -> int:
    return SEVERITIES.index(severity)


@dataclass(frozen=True)
class Finding:
    rule: str
    severity: str
    tool: str
    message: str
    path: str = ""
    provider: str = "mcp"
    docs: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Tool:
    name: str
    description: str | None
    schema: object  # usually a dict; anything else is reported by the linter
    raw: dict = field(default_factory=dict)
    has_schema: bool = True
    origin: str = ""  # client config server name, when the tool was loaded from one
