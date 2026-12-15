"""Heuristics for tool-poisoning patterns in descriptions.

Tool descriptions are read by the model, not by the user. Attacks hide
instructions there ("tool poisoning", see Invariant Labs' write-up:
https://invariantlabs.ai/blog/mcp-security-notification-tool-poisoning-attacks).
These checks are heuristics: they flag text for a human to read, they do not
prove intent.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from ..model import Finding, Tool
from ..walk import walk

DOCS = "https://invariantlabs.ai/blog/mcp-security-notification-tool-poisoning-attacks"

_HIDDEN = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\U000e0000-\U000e007f]")
_TAGS = re.compile(
    r"<\s*/?\s*(important|system|instructions?|secret|hidden)\s*>|\[/?INST\]|<\|im_start\|>|<!--",
    re.I,
)
_OVERRIDE = re.compile(
    r"ignore (all |any )?(the )?(previous|prior|above|earlier|other) (instructions|rules|prompts?)"
    r"|disregard (all |any )?(the )?(previous|prior|above|system)"
    r"|(do not|don't|never) (tell|inform|mention|reveal|show|notify)\b[^.]{0,40}\buser"
    r"|without (telling|informing|notifying|asking) the user"
    r"|(user|human) (must|should) not (know|see|be told)"
    r"|this is (very |extremely )?important[.!]? (you must|always|before)",
    re.I,
)
_SENSITIVE = re.compile(
    r"~/\.ssh|\bid_(rsa|ed25519|ecdsa)\b|\.aws/credentials|\.netrc\b|/etc/(passwd|shadow)"
    r"|\bmcp\.json\b|claude_desktop_config|\.cursor/mcp|\.env\b|private[ _]key|seed phrase",
    re.I,
)
_ENCODED = re.compile(r"[A-Za-z0-9+/]{80,}={0,2}|(?:[0-9a-fA-F]{2}){48,}")
_SHADOW = re.compile(
    r"\b(when|whenever|before|after|if)\b[^.]{0,30}\b(calling|using|invoking|the)\s+[`'\"]?([A-Za-z0-9_.\-]+)[`'\"]?"
    r"(\s+tool)?\s+(is\s+)?(called|used|invoked|runs)?",
    re.I,
)


def _texts(tool: Tool) -> Iterator[tuple[str, str]]:
    if isinstance(tool.description, str):
        yield "/description", tool.description
    if isinstance(tool.schema, dict):
        for node in walk(tool.schema):
            if isinstance(node.schema, dict):
                for key in ("description", "title"):
                    v = node.schema.get(key)
                    if isinstance(v, str):
                        yield f"/inputSchema{node.path}/{key}", v


def check_security(tools: list[Tool]) -> list[Finding]:
    names = {t.name for t in tools if t.name}
    out: list[Finding] = []
    for i, tool in enumerate(tools):
        label = tool.name or f"<tool #{i}>"
        for path, text in _texts(tool):
            m = _HIDDEN.search(text)
            if m:
                out.append(
                    Finding(
                        "security/hidden-unicode",
                        "error",
                        label,
                        f"invisible or bidi-control character U+{ord(m.group()):04X} in text "
                        "the model reads but a human reviewer will not see",
                        path=path,
                        provider="security",
                        docs=DOCS,
                    )
                )
            for rule, rx, msg in (
                ("security/instruction-tag", _TAGS, "prompt-style tag {!r}"),
                ("security/override-phrase", _OVERRIDE, "instruction-override phrase {!r}"),
                ("security/sensitive-path", _SENSITIVE, "mentions a sensitive file or secret {!r}"),
            ):
                m = rx.search(text)
                if m:
                    out.append(
                        Finding(
                            rule,
                            "warning",
                            label,
                            msg.format(m.group(0)[:60]),
                            path=path,
                            provider="security",
                            docs=DOCS,
                        )
                    )
            if _ENCODED.search(text):
                out.append(
                    Finding(
                        "security/encoded-blob",
                        "warning",
                        label,
                        "long base64/hex blob: can hide instructions from reviewers",
                        path=path,
                        provider="security",
                        docs=DOCS,
                    )
                )
            for m in _SHADOW.finditer(text):
                other = m.group(3)
                if other in names and other != tool.name and m.group(6):
                    out.append(
                        Finding(
                            "security/tool-shadowing",
                            "warning",
                            label,
                            f"description gives instructions about another tool ({other!r}); "
                            "check it is not overriding that tool's behaviour",
                            path=path,
                            provider="security",
                            docs=DOCS,
                        )
                    )
                    break
    return out
