"""Payload allowlist and history sanitiser for anything sent to an LLM.

Allowed: the text of the last MAX_TURNS chat turns (user and assistant), each truncated to MAX_CHARS.
Removed from that text: bearer tokens, confirmation IDs, UUIDs, emails, long digit runs (phones, IDs),
and coordinates. Profiles, addresses, order history, database rows and restaurant descriptions are never
passed to this module at all; the agent only hands it chat text.
"""

from __future__ import annotations

import re

from app.llm.base import ChatTurn

MAX_TURNS = 6
MAX_CHARS = 500

_PATTERNS = [
    (re.compile(r"\btg_[A-Za-z0-9_-]{10,}"), "[token]"),
    (re.compile(r"\b(cf|rc)_[A-Za-z0-9_-]{10,}"), "[confirmation]"),
    (re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"), "[id]"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[email]"),
    (re.compile(r"-?\d{1,3}\.\d{4,}\s*,\s*-?\d{1,3}\.\d{4,}"), "[coordinates]"),
    (re.compile(r"\d{7,}"), "[number]"),
    # user-typed delivery details: house/flat/plot fragments, numbered roads and Indian PIN codes
    (re.compile(r"\b(?:flat|house|h\.?\s?no|door|plot|apartment|apt|floor|tower|wing|block|sector)\b\.?\s*[#:]?\s*"
                r"[\w/-]*\d[\w/-]*", re.IGNORECASE), "[address]"),
    (re.compile(r"\b\d{1,4}\s*(?:st|nd|rd|th)?\s+(?:cross|main|road|rd|street|lane|marg|nagar|layout)\b",
                re.IGNORECASE), "[address]"),
    (re.compile(r"\b[1-9]\d{5}\b(?!\s*(?:rs|inr|rupees))"), "[pin]"),
]


def scrub(text: str) -> str:
    out = text[:MAX_CHARS]
    for pattern, replacement in _PATTERNS:
        out = pattern.sub(replacement, out)
    return out


def sanitize_history(turns: list[ChatTurn]) -> list[ChatTurn]:
    return [ChatTurn(t.role, scrub(t.text)) for t in turns[-MAX_TURNS:] if t.role in ("user", "assistant")]
