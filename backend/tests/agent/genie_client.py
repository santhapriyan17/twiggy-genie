"""Drives Genie over its real SSE endpoint and records events."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx


@dataclass
class Turn:
    messages: list[str] = field(default_factory=list)
    tools: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    done: dict[str, Any] | None = None
    error: dict[str, Any] | None = None

    @property
    def tool_names(self) -> list[str]:
        return [t["tool"] for t in self.tools]

    @property
    def text(self) -> str:
        return "\n".join(self.messages)

    @property
    def state(self) -> str | None:
        return self.done["state"] if self.done else None


class Genie:
    def __init__(self, base: str, token: str):
        self.base = base
        self.h = {"Authorization": f"Bearer {token}"}
        self.c = httpx.Client(timeout=60)
        s = self.c.post(f"{base}/api/genie/sessions", headers=self.h).json()
        self.sid, self.version = s["session_id"], s["version"]

    def say(self, text: str, version: int | None = None) -> Turn:
        turn = Turn()
        body = {"text": text, "session_version": self.version if version is None else version}
        with self.c.stream("POST", f"{self.base}/api/genie/sessions/{self.sid}/messages", headers=self.h, json=body) as r:
            assert r.status_code == 200, r.read()
            for line in r.iter_lines():
                if not line.startswith("data: "):
                    continue
                e = json.loads(line[6:])
                turn.events.append(e)
                if e["type"] == "message":
                    turn.messages.append(e["text"])
                elif e["type"] == "trace":
                    turn.tools.append(e)
                elif e["type"] == "done":
                    turn.done = e
                    self.version = e["session_version"]
                elif e["type"] == "error":
                    turn.error = e
        return turn
