"""Genie's only path to the domain: an official MCP client talking to our own /mcp with the user's token."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from mcp import Client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

log = logging.getLogger("twiggy.genie")
REDACTED_ARGS = frozenset({"confirmation_id"})
TRANSPORT_ERROR = "MCP_UNAVAILABLE"  # agent-side code: the tool call itself failed (timeout, network)


@dataclass
class ToolOutcome:
    tool: str
    arguments: dict[str, Any]
    ok: bool
    data: dict[str, Any] | None
    error: dict[str, Any] | None
    latency_ms: float

    @property
    def code(self) -> str | None:
        return self.error["code"] if self.error else None

    def trace(self) -> dict[str, Any]:
        """Public trace event. Confirmation capabilities never leave the server."""
        args = {k: ("[redacted]" if k in REDACTED_ARGS else v) for k, v in self.arguments.items()}
        return {"tool": self.tool, "arguments": args, "ok": self.ok, "error_code": self.code,
                "latency_ms": round(self.latency_ms, 1)}


@dataclass
class MCPGateway:
    url: str
    token: str
    timeout_s: float = 20.0
    calls: list[ToolOutcome] = field(default_factory=list)

    async def __aenter__(self) -> MCPGateway:
        self._http = create_mcp_http_client(headers={"Authorization": f"Bearer {self.token}"})
        self._client_cm = Client(streamable_http_client(self.url, http_client=self._http))
        self._client = await self._client_cm.__aenter__()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        try:
            await self._client_cm.__aexit__(*exc)
        finally:
            await self._http.aclose()

    async def call(self, tool: str, arguments: dict[str, Any]) -> ToolOutcome:
        args = {k: v for k, v in arguments.items() if v is not None and v != []}
        start = time.perf_counter()
        try:
            result = await asyncio.wait_for(self._client.call_tool(tool, args), timeout=self.timeout_s)
            payload = result.structured_content or {}
            outcome = ToolOutcome(tool, args, bool(payload.get("ok")) and not result.is_error, payload.get("data"),
                                  payload.get("error"), (time.perf_counter() - start) * 1000)
        except (TimeoutError, OSError) as exc:
            log.warning("MCP call %s failed: %s", tool, type(exc).__name__)
            outcome = ToolOutcome(tool, args, False, None,
                                  {"code": TRANSPORT_ERROR, "message": "The ordering service did not respond.",
                                   "details": {}}, (time.perf_counter() - start) * 1000)
        self.calls.append(outcome)
        return outcome
