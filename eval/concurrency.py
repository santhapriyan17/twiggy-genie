"""Concurrency checks over MCP with the official client.

1. Duplicate placement: one user fires N place_order calls with the same confirmation_id at the same moment.
   Exactly one order may exist afterwards.
2. Load: U independent users run the full flow (search, menu, add, preview, place, track, cancel) at the same time.
   Reports error count, wall time, throughput and per-tool p50/p95/max.

Usage: python eval/concurrency.py --base-url http://127.0.0.1:8000 [--dupes 10] [--users 20]
No LLM is involved (no Groq quota). Numbers are for this machine, this network and this run only.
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

PROFILE = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 2000}


async def token(base: str) -> str:
    async with httpx.AsyncClient(timeout=30) as h:
        r = await h.post(f"{base}/api/eval/token", json=PROFILE)
        r.raise_for_status()
        return r.json()["token"]


class User:
    def __init__(self, base: str, tok: str) -> None:
        self.http = create_mcp_http_client(headers={"Authorization": f"Bearer {tok}"})
        self.cm = Client(streamable_http_client(f"{base}/mcp", http_client=self.http))

    async def __aenter__(self) -> Client:
        return await self.cm.__aenter__()

    async def __aexit__(self, *exc: object) -> None:
        await self.cm.__aexit__(*exc)
        await self.http.aclose()


async def duplicate_placement(base: str, n: int) -> dict:
    tok = await token(base)
    async with User(base, tok) as c:
        await c.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1, "replace_cart": True})
        cid = (await c.call_tool("preview_order", {})).structured_content["data"]["confirmation_id"]
    # n separate MCP sessions, each opened inside its own task, all released together once every one is connected
    gate = asyncio.Event()
    ready = 0

    async def fire() -> dict:
        nonlocal ready
        async with User(base, tok) as c:
            ready += 1
            if ready == n:
                gate.set()
            await gate.wait()
            return (await c.call_tool("place_order", {"confirmation_id": cid})).structured_content

    results = await asyncio.gather(*(fire() for _ in range(n)))
    async with httpx.AsyncClient(timeout=30) as h:
        orders = (await h.get(f"{base}/api/orders", headers={"Authorization": f"Bearer {tok}"})).json()
    ids = {r["data"]["order_id"] for r in results if r.get("ok")}
    if orders:
        async with User(base, tok) as c:
            await c.call_tool("cancel_order", {"order_id": orders[0]["order_id"], "reason": "concurrency check"})
    return {"concurrent_place_calls": n, "succeeded": sum(1 for r in results if r.get("ok")),
            "distinct_order_ids": len(ids), "orders_in_database": len(orders),
            "idempotent_replays": sum(1 for r in results if r.get("ok") and r["data"]["idempotent_replay"]),
            "pass": len(orders) == 1 and len(ids) == 1}


async def load(base: str, users: int) -> dict:
    timings: dict[str, list[float]] = {}
    errors: list[str] = []
    toks = await asyncio.gather(*(token(base) for _ in range(users)))

    async def flow(tok: str) -> None:
        async with User(base, tok) as c:
            async def call(name: str, args: dict) -> dict:
                t0 = time.perf_counter()
                r = (await c.call_tool(name, args)).structured_content
                timings.setdefault(name, []).append((time.perf_counter() - t0) * 1000)
                if not r.get("ok"):
                    errors.append(f"{name}:{r['error']['code']}")
                return r
            s = await call("search_restaurants", {"query": "dosa"})
            rid = s["data"]["results"][0]["restaurant_id"]
            dish = s["data"]["results"][0]["top_dishes"][0]["dish_id"]
            await call("get_menu", {"restaurant_id": rid})
            await call("add_to_cart", {"dish_id": dish, "quantity": 1, "replace_cart": True})
            p = await call("preview_order", {})
            o = await call("place_order", {"confirmation_id": p["data"]["confirmation_id"]})
            await call("track_order", {"order_id": o["data"]["order_id"]})
            await call("cancel_order", {"order_id": o["data"]["order_id"]})

    t0 = time.perf_counter()
    outcomes = await asyncio.gather(*(flow(t) for t in toks), return_exceptions=True)
    wall = time.perf_counter() - t0
    crashes = [f"{type(o).__name__}" for o in outcomes if isinstance(o, BaseException)]
    calls = sum(len(v) for v in timings.values())

    def pct(v: list[float], q: float) -> float:
        s = sorted(v)
        return round(s[min(len(s) - 1, max(0, int(round(q * len(s))) - 1))], 1)

    return {"users": users, "tool_calls": calls, "wall_seconds": round(wall, 2),
            "calls_per_second": round(calls / wall, 1), "business_errors": errors, "crashes": crashes,
            "per_tool_ms": {k: {"n": len(v), "p50": round(statistics.median(v), 1), "p95": pct(v, 0.95),
                                "max": round(max(v), 1)} for k, v in timings.items()},
            "pass": not errors and not crashes}


async def main_async(base: str, dupes: int, users: int) -> dict:
    return {"base_url": base, "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "duplicate_placement": await duplicate_placement(base, dupes), "load": await load(base, users)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--dupes", type=int, default=10)
    ap.add_argument("--users", type=int, default=20)
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    result = asyncio.run(main_async(a.base_url.rstrip("/"), a.dupes, a.users))
    text = json.dumps(result, indent=2)
    print(text)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text)
    raise SystemExit(0 if result["duplicate_placement"]["pass"] and result["load"]["pass"] else 1)


if __name__ == "__main__":
    main()
