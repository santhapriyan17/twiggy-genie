"""Thin helpers around the official MCP Python client for tests."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from typing import Any

from mcp import Client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client


@contextlib.asynccontextmanager
async def mcp_client(base: str, token: str, mode: str = "auto") -> AsyncIterator[Any]:
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {token}"})
    try:
        async with Client(streamable_http_client(f"{base}/mcp", http_client=http), mode=mode) as c:
            yield c
    finally:
        await http.aclose()


async def call(client: Any, name: str, args: dict[str, Any] | None = None) -> tuple[bool, dict[str, Any]]:
    r = await client.call_tool(name, args or {})
    sc = r.structured_content
    assert sc is not None, f"{name} returned no structuredContent"
    assert bool(r.is_error) == (not sc["ok"]), f"isError must mirror ok for {name}"
    return sc["ok"], sc
