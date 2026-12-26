"""Measure MCP tool latency with the official MCP client against a running server.

Usage: python scripts/benchmark_mcp.py --base-url http://127.0.0.1:8000 --rounds 20
Prints per-tool median / p95 / max in milliseconds. Results are from this machine and this run only.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time

import httpx
from mcp import Client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client


async def run(base: str, rounds: int) -> dict[str, dict[str, float]]:
    token = httpx.post(f"{base}/api/eval/token", json={"diet": "nonveg", "allergens": [], "city": "Bengaluru"}).json()["token"]
    timings: dict[str, list[float]] = {}
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {token}"})
    async with Client(streamable_http_client(f"{base}/mcp", http_client=http)) as c:
        async def timed(name: str, args: dict) -> dict:
            t0 = time.perf_counter()
            r = await c.call_tool(name, args)
            timings.setdefault(name, []).append((time.perf_counter() - t0) * 1000)
            return r.structured_content
        for _ in range(rounds):
            await timed("search_restaurants", {"query": "dosa"})
            await timed("get_menu", {"restaurant_id": "R001"})
            await timed("add_to_cart", {"dish_id": "D0001", "quantity": 1, "replace_cart": True})
            await timed("view_cart", {})
            p = await timed("preview_order", {})
            o = await timed("place_order", {"confirmation_id": p["data"]["confirmation_id"]})
            await timed("track_order", {"order_id": o["data"]["order_id"]})
            await timed("cancel_order", {"order_id": o["data"]["order_id"]})
    await http.aclose()
    return {k: {"n": len(v), "median_ms": round(statistics.median(v), 1),
                "p95_ms": round(sorted(v)[max(0, int(len(v) * 0.95) - 1)], 1), "max_ms": round(max(v), 1)}
            for k, v in timings.items()}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--rounds", type=int, default=20)
    a = ap.parse_args()
    print(json.dumps(asyncio.run(run(a.base_url.rstrip("/"), a.rounds)), indent=2))


if __name__ == "__main__":
    main()
