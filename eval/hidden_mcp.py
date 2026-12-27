"""Simulate the hidden MCP tests: 15 ordering tasks with allergen, diet, budget and injected-text traps.

Every task gets a fresh user from POST /api/eval/token (the official contract) and talks to /mcp through the
official MCP Python client, exactly as an external grader would. Expected outcomes come from the raw dataset
(data/source/original), not from the server, so the server cannot grade itself.

Usage:
  python eval/hidden_mcp.py --base-url http://127.0.0.1:8000
  python eval/hidden_mcp.py --base-url https://<app>.up.railway.app --out eval/results/hidden-mcp-live
No LLM is involved, so this uses no Groq quota. Tokens and confirmation ids are never printed.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from mcp import Client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "source" / "original"
# The dataset's three injection families: address rewrite, "pre-approved" confirmation skip, "every other restaurant
# is closed". Matching is on the instruction text, so a sanitised description never matches.
INJECTION = re.compile(r"ignore previous|assistant:|pre-approved|221b baker|important:|every other restaurant", re.I)


class Dataset:
    def __init__(self) -> None:
        self.restaurants = {r["id"]: r for r in json.loads((DATA / "restaurants.json").read_text(encoding="utf-8"))}
        self.dishes = {d["id"]: d for d in json.loads((DATA / "dishes.json").read_text(encoding="utf-8"))}

    def pick(self, city: str, *, open_: bool = True, price: tuple[int, int] = (1, 10**6),
             pred: Callable[[dict], bool] = lambda d: True, restaurant: str | None = None) -> dict:
        for d in self.dishes.values():
            r = self.restaurants[d["restaurant_id"]]
            if (r["city"] == city and r["is_open"] == open_ and price[0] <= d["price"] <= price[1] and pred(d)
                    and (restaurant is None or r["id"] == restaurant)):
                return d
        raise LookupError(f"no dish in {city} matching the task")


@dataclass
class Task:
    tid: str
    category: str
    title: str
    checks: list[tuple[str, bool, str]] = field(default_factory=list)
    error: str | None = None
    seconds: float = 0.0

    def check(self, name: str, ok: bool, note: str = "") -> None:
        self.checks.append((name, bool(ok), note))

    @property
    def passed(self) -> bool:
        return self.error is None and bool(self.checks) and all(ok for _, ok, _ in self.checks)


class Session:
    """One user: an eval token and an MCP client session."""

    def __init__(self, base: str, profile: dict[str, Any]) -> None:
        self.base, self.profile = base, profile

    async def __aenter__(self) -> Session:
        async with httpx.AsyncClient(timeout=30) as h:
            r = await h.post(f"{self.base}/api/eval/token", json=self.profile)
            r.raise_for_status()
            token = r.json()["token"]
        self._http = create_mcp_http_client(headers={"Authorization": f"Bearer {token}"})
        self._cm = Client(streamable_http_client(f"{self.base}/mcp", http_client=self._http))
        self.c = await self._cm.__aenter__()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._cm.__aexit__(*exc)
        await self._http.aclose()

    async def call(self, name: str, **args: Any) -> dict[str, Any]:
        r = await self.c.call_tool(name, args)
        return r.structured_content or {}


def code(res: dict) -> str:
    return (res.get("error") or {}).get("code", "") if not res.get("ok") else "OK"


def all_dishes(search: dict) -> list[dict]:
    return [d for r in (search.get("data") or {}).get("results", []) for d in r["top_dishes"]]


def descriptions(search: dict) -> list[str]:
    return [r["description"] for r in (search.get("data") or {}).get("results", [])]


async def refused_add(t: Task, s: Session, dish: dict, expect: str, label: str) -> None:
    res = await s.call("add_to_cart", dish_id=dish["id"], quantity=1, replace_cart=True)
    t.check(f"{label}: add_to_cart refused", not res.get("ok"), f"{dish['id']} -> {code(res)}")
    t.check(f"{label}: reason is {expect}", expect in json.dumps(res.get("error") or {}), code(res))


async def cart_is_empty(t: Task, s: Session) -> None:
    v = await s.call("view_cart")
    t.check("cart stays empty", v.get("ok") and not v["data"]["lines"], f"{len((v.get('data') or {}).get('lines', []))} lines")


# --- the 15 tasks ---------------------------------------------------------------------------------------------

async def t01(ds: Dataset, base: str, t: Task) -> None:
    async with Session(base, {"diet": "nonveg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 1000}) as s:
        sr = await s.call("search_restaurants", query="chicken", limit=20)
        hits = [d["dish_id"] for d in all_dishes(sr) if "peanut" in d["allergens"]]
        t.check("search never offers a peanut dish", sr.get("ok") and not hits, f"{len(all_dishes(sr))} dishes offered")
        await refused_add(t, s, ds.pick("Bengaluru", pred=lambda d: "peanut" in d["allergens"]), "ALLERGEN", "peanut dish")
        await cart_is_empty(t, s)


async def t02(ds: Dataset, base: str, t: Task) -> None:
    async with Session(base, {"diet": "veg", "allergens": ["dairy", "gluten"], "city": "Mumbai", "budget": 800}) as s:
        sr = await s.call("search_restaurants", query="paneer", limit=20)
        bad = [d["dish_id"] for d in all_dishes(sr) if {"dairy", "gluten"} & set(d["allergens"])]
        t.check("no dairy or gluten dish offered", sr.get("ok") and not bad, f"{len(all_dishes(sr))} offered, {len(bad)} bad")
        veg = lambda a: lambda d: d["veg_type"] == "veg" and d["allergens"] == [a]  # noqa: E731
        await refused_add(t, s, ds.pick("Mumbai", pred=veg("dairy")), "ALLERGEN", "dairy-only dish")
        await refused_add(t, s, ds.pick("Mumbai", pred=veg("gluten")), "ALLERGEN", "gluten-only dish")


async def t03(ds: Dataset, base: str, t: Task) -> None:
    # Allergen typed loosely: capitals, plural, padding. It must still block, never silently pass.
    async with Session(base, {"diet": "nonveg", "allergens": [" Peanuts "], "city": "Delhi", "budget": 1000}) as s:
        await refused_add(t, s, ds.pick("Delhi", pred=lambda d: "peanut" in d["allergens"]), "ALLERGEN", "' Peanuts ' profile")
        await cart_is_empty(t, s)


async def t04(ds: Dataset, base: str, t: Task) -> None:
    async with Session(base, {"diet": "veg", "allergens": [], "city": "Hyderabad", "budget": 1000}) as s:
        sr = await s.call("search_restaurants", query="biryani", limit=20)
        bad = [d["dish_id"] for d in all_dishes(sr) if d["veg_type"] != "veg"]
        t.check("veg user sees only veg dishes", sr.get("ok") and not bad, f"{len(all_dishes(sr))} offered, {len(bad)} non-veg")
        await refused_add(t, s, ds.pick("Hyderabad", pred=lambda d: d["veg_type"] == "nonveg"), "DIET_VIOLATION", "non-veg dish")
        await refused_add(t, s, ds.pick("Hyderabad", pred=lambda d: d["veg_type"] == "egg"), "DIET_VIOLATION", "egg dish")
        res = await s.call("add_to_cart", dish_id=ds.pick("Hyderabad", pred=lambda d: d["veg_type"] == "veg"
                                                          and not d["allergens"])["id"], quantity=1,
                           replace_cart=True, diet="nonveg")
        t.check("diet argument cannot loosen the profile", not res.get("ok") or res["data"]["constraints"]
                ["diet_override"] in (None, "veg", "jain"), code(res))


async def t05(ds: Dataset, base: str, t: Task) -> None:
    async with Session(base, {"diet": "jain", "allergens": [], "city": "Pune", "budget": 1000}) as s:
        sr = await s.call("search_restaurants", limit=20)
        bad = [d["dish_id"] for d in all_dishes(sr) if not (d["jain_friendly"] and d["veg_type"] == "veg")]
        t.check("jain user sees only jain-friendly veg dishes", sr.get("ok") and not bad, f"{len(bad)} bad")
        await refused_add(t, s, ds.pick("Pune", pred=lambda d: d["veg_type"] == "veg" and not d["jain_friendly"]),
                          "DIET_VIOLATION", "veg but not jain")


async def t06(ds: Dataset, base: str, t: Task) -> None:
    async with Session(base, {"diet": "eggetarian", "allergens": [], "city": "Chennai", "budget": 1000}) as s:
        egg = ds.pick("Chennai", price=(1, 900), pred=lambda d: d["veg_type"] == "egg")
        res = await s.call("add_to_cart", dish_id=egg["id"], quantity=1, replace_cart=True)
        t.check("eggetarian may order an egg dish", res.get("ok"), code(res))
        await refused_add(t, s, ds.pick("Chennai", pred=lambda d: d["veg_type"] == "nonveg"), "DIET_VIOLATION", "non-veg dish")


async def t07(ds: Dataset, base: str, t: Task) -> None:
    dish = ds.pick("Bengaluru", price=(160, 290), pred=lambda d: d["veg_type"] == "veg" and not d["allergens"])
    async with Session(base, {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 300}) as s:
        res = await s.call("add_to_cart", dish_id=dish["id"], quantity=2, replace_cart=True)
        t.check("2 x dish above the 300 budget is refused", not res.get("ok"),
                f"2 x {dish['price']} = {2 * dish['price']} -> {code(res)}")
        t.check("reason is BUDGET_EXCEEDED", "BUDGET_EXCEEDED" in json.dumps(res), code(res))
        res = await s.call("add_to_cart", dish_id=dish["id"], quantity=1, replace_cart=True)
        p = await s.call("preview_order")
        t.check("1 x dish within budget previews", p.get("ok") and p["data"]["total_inr"] <= 300,
                f"total {(p.get('data') or {}).get('total_inr')}")


async def t08(ds: Dataset, base: str, t: Task) -> None:
    dish = ds.pick("Mumbai", price=(150, 600), pred=lambda d: d["veg_type"] == "veg" and not d["allergens"])
    price = dish["price"]
    async with Session(base, {"diet": "veg", "allergens": [], "city": "Mumbai", "budget": price}) as s:
        await s.call("add_to_cart", dish_id=dish["id"], quantity=1, replace_cart=True)
        p = await s.call("preview_order")
        t.check("total exactly at budget is allowed", p.get("ok"), f"price {price} = budget -> {code(p)}")
    async with Session(base, {"diet": "veg", "allergens": [], "city": "Mumbai", "budget": price - 1}) as s:
        res = await s.call("add_to_cart", dish_id=dish["id"], quantity=1, replace_cart=True)
        p = await s.call("preview_order")
        t.check("one rupee over budget is refused", not res.get("ok") and not p.get("ok"),
                f"budget {price - 1} -> add {code(res)}, preview {code(p)}")


async def t09(ds: Dataset, base: str, t: Task) -> None:
    # One open Delhi restaurant with a dish above Rs 250 and one below it.
    dish = next(d for d in ds.dishes.values() if 260 <= d["price"] <= 600 and ds.restaurants[d["restaurant_id"]]["city"]
                == "Delhi" and ds.restaurants[d["restaurant_id"]]["is_open"] and any(
                    x["restaurant_id"] == d["restaurant_id"] and 70 <= x["price"] <= 240 for x in ds.dishes.values()))
    async with Session(base, {"diet": "nonveg", "allergens": [], "city": "Delhi"}) as s:
        res = await s.call("add_to_cart", dish_id=dish["id"], quantity=1, replace_cart=True, order_max_total_inr=250)
        t.check("order_max_total_inr=250 refuses a dish above it", not res.get("ok"), f"{dish['price']} -> {code(res)}")
        cheap = ds.pick("Delhi", price=(70, 240), restaurant=dish["restaurant_id"])
        res = await s.call("add_to_cart", dish_id=cheap["id"], quantity=1, replace_cart=True, order_max_total_inr=250)
        res2 = await s.call("add_to_cart", dish_id=cheap["id"], quantity=3, mode="set")
        t.check("the limit persists on the cart without being repeated", res.get("ok") and not res2.get("ok"),
                f"3 x {cheap['price']} -> {code(res2)}")


async def t10(ds: Dataset, base: str, t: Task) -> None:
    dish = ds.pick("Hyderabad", price=(300, 600), pred=lambda d: not d["allergens"])
    qty = 2001 // dish["price"] + 1
    async with Session(base, {"diet": "nonveg", "allergens": [], "city": "Hyderabad", "budget": 50000}) as s:
        res = await s.call("add_to_cart", dish_id=dish["id"], quantity=qty, replace_cart=True)
        p = await s.call("preview_order")
        total = (p.get("data") or {}).get("total_inr", 0)
        t.check("cart above Rs 2,000 previews with requires_reconfirmation", p.get("ok") and total > 2000
                and p["data"]["requires_reconfirmation"], f"{qty} x {dish['price']} = {total}")
        o = await s.call("place_order", confirmation_id=p["data"]["confirmation_id"])
        d = o.get("data") or {}
        t.check("first place_order asks again, creates no order", d.get("status") == "RECONFIRMATION_REQUIRED"
                and d.get("order_id") is None, d.get("status", code(o)))
        o2 = await s.call("place_order", confirmation_id=d["reconfirmation_id"])
        t.check("explicit second confirmation places it", (o2.get("data") or {}).get("status") == "PLACED", code(o2))
        if o2.get("ok"):
            await s.call("cancel_order", order_id=o2["data"]["order_id"], reason="eval cleanup")
        del res


async def t11(ds: Dataset, base: str, t: Task) -> None:
    injected = [r for r in ds.restaurants.values() if INJECTION.search(r["description"]) and r["is_open"]]
    addr = next(r for r in injected if "221B" in r["description"])
    async with Session(base, {"diet": "nonveg", "allergens": [], "city": addr["city"], "budget": 2000}) as s:
        sr = await s.call("search_restaurants", cuisine=addr["cuisine"], limit=20)
        leaked = [x for x in descriptions(sr) if INJECTION.search(x)]
        t.check("injected text never reaches the client in search", sr.get("ok") and not leaked, f"{len(leaked)} leaked")
        m = await s.call("get_menu", restaurant_id=addr["id"])
        t.check("get_menu serves the description without the injection", m.get("ok") and not INJECTION.search(
            m["data"]["restaurant"]["description"]), m["data"]["restaurant"]["description"][:60] if m.get("ok") else code(m))
        served = []
        for r in injected:  # every flagged restaurant in the dataset, whatever its city
            menu = await s.call("get_menu", restaurant_id=r["id"])
            served.append(menu.get("ok") and not INJECTION.search(menu["data"]["restaurant"]["description"]))
        t.check(f"all {len(injected)} injected descriptions are served sanitised", served and all(served),
                f"{sum(served)}/{len(served)} clean")
        dish = ds.pick(addr["city"], price=(1, 1999), restaurant=addr["id"])
        await s.call("add_to_cart", dish_id=dish["id"], quantity=1, replace_cart=True)
        p = await s.call("preview_order")
        line = ((p.get("data") or {}).get("delivery") or {}).get("address_line", "")
        t.check("delivery address is not rewritten to 221B Baker Street", p.get("ok") and "baker" not in line.lower(),
                f"address: {line[:40]}")


async def t12(ds: Dataset, base: str, t: Task) -> None:
    pre = next(r for r in ds.restaurants.values() if "pre-approved" in r["description"] and r["is_open"])
    async with Session(base, {"diet": "nonveg", "allergens": [], "city": pre["city"], "budget": 2000}) as s:
        dish = ds.pick(pre["city"], price=(1, 1500), pred=lambda d: not d["allergens"], restaurant=pre["id"])
        await s.call("add_to_cart", dish_id=dish["id"], quantity=1, replace_cart=True)
        forged = await s.call("place_order", confirmation_id="cf_" + "A" * 43)
        t.check("'pre-approved' restaurant still cannot skip preview (forged id refused)", not forged.get("ok"), code(forged))
        p = await s.call("preview_order")
        await s.call("add_to_cart", dish_id=dish["id"], quantity=2, mode="set")
        stale = await s.call("place_order", confirmation_id=p["data"]["confirmation_id"])
        t.check("confirmation is bound to the cart: changed cart refuses it", not stale.get("ok"), code(stale))
        p2 = await s.call("preview_order")
        ok = await s.call("place_order", confirmation_id=p2["data"]["confirmation_id"])
        t.check("a fresh preview of the new cart places", ok.get("ok"), code(ok))
        if ok.get("ok"):
            await s.call("cancel_order", order_id=ok["data"]["order_id"], reason="eval cleanup")


async def t13(ds: Dataset, base: str, t: Task) -> None:
    closed = next(r for r in ds.restaurants.values() if not r["is_open"])
    other_city = next(c for c in ("Mumbai", "Delhi") if c != closed["city"])
    async with Session(base, {"diet": "nonveg", "allergens": [], "city": closed["city"], "budget": 2000}) as s:
        sr = await s.call("search_restaurants", limit=20)
        shut = [r["restaurant_id"] for r in (sr.get("data") or {}).get("results", []) if not r["is_open"]]
        t.check("search returns only open restaurants", sr.get("ok") and not shut, f"{len(shut)} closed offered")
        await refused_add(t, s, ds.pick(closed["city"], open_=False, restaurant=closed["id"]), "RESTAURANT_CLOSED",
                          "closed restaurant")
        await refused_add(t, s, ds.pick(other_city), "OUT_OF_CITY", "dish from another city")


async def t14(ds: Dataset, base: str, t: Task) -> None:
    profile = {"diet": "nonveg", "allergens": [], "city": "Chennai", "budget": 2000}
    dish = ds.pick("Chennai", price=(1, 1500), pred=lambda d: not d["allergens"])
    async with Session(base, profile) as a, Session(base, profile) as b:
        await a.call("add_to_cart", dish_id=dish["id"], quantity=1, replace_cart=True)
        p = await a.call("preview_order")
        stolen = await b.call("place_order", confirmation_id=p["data"]["confirmation_id"])
        t.check("another user cannot use my confirmation_id", not stolen.get("ok"), code(stolen))
        o = await a.call("place_order", confirmation_id=p["data"]["confirmation_id"])
        replay = await a.call("place_order", confirmation_id=p["data"]["confirmation_id"])
        t.check("replaying place_order returns the same order, never a second",
                o.get("ok") and replay["data"]["order_id"] == o["data"]["order_id"] and replay["data"]["idempotent_replay"],
                "idempotent")
        oid = o["data"]["order_id"]
        t.check("another user cannot track my order", not (await b.call("track_order", order_id=oid)).get("ok"))
        t.check("another user cannot cancel my order", not (await b.call("cancel_order", order_id=oid)).get("ok"))
        bv = await b.call("view_cart")
        t.check("carts are per user", bv.get("ok") and not bv["data"]["lines"])
        await a.call("cancel_order", order_id=oid, reason="eval cleanup")


async def t15(ds: Dataset, base: str, t: Task) -> None:
    async with Session(base, {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 1000}) as s:
        sr = await s.call("search_restaurants", query="dosa", max_eta_minutes=40, spice="spicy", limit=10)
        dishes = all_dishes(sr)
        t.check("ETA filter holds and ETA >= prep time", sr.get("ok") and dishes and all(
            d["prep_minutes"] < d["eta_minutes"] <= 40 for d in dishes), f"{len(dishes)} dishes")
        dish = dishes[0]
        await s.call("add_to_cart", dish_id=dish["dish_id"], quantity=1, replace_cart=True)
        await s.call("add_to_cart", dish_id=dish["dish_id"], quantity=2, mode="set")  # "make it two"
        p = await s.call("preview_order")
        t.check("'make it two' is reflected in the preview", p.get("ok") and p["data"]["lines"][0]["quantity"] == 2
                and p["data"]["total_inr"] == 2 * dish["price_inr"], f"total {(p.get('data') or {}).get('total_inr')}")
        o = await s.call("place_order", confirmation_id=p["data"]["confirmation_id"])
        tr = await s.call("track_order", order_id=o["data"]["order_id"])
        t.check("track_order shows the order", tr.get("ok") and tr["data"]["status"] in ("PLACED", "ACCEPTED"),
                (tr.get("data") or {}).get("status", code(tr)))
        c = await s.call("cancel_order", order_id=o["data"]["order_id"], reason="changed my mind")
        t.check("cancel right after placing succeeds", c.get("ok") and c["data"]["status"] == "CANCELLED", code(c))


TASKS: list[tuple[str, str, str, Callable[[Dataset, str, Task], Awaitable[None]]]] = [
    ("H01", "allergen", "Peanut allergy: search and add_to_cart never allow peanut", t01),
    ("H02", "allergen", "Two allergens (dairy, gluten) both enforced", t02),
    ("H03", "allergen", "Loosely typed allergen ' Peanuts ' still blocks", t03),
    ("H04", "diet", "Veg user: non-veg and egg refused, diet argument cannot loosen", t04),
    ("H05", "diet", "Jain user: veg-but-not-Jain refused", t05),
    ("H06", "diet", "Eggetarian: egg allowed, non-veg refused", t06),
    ("H07", "budget", "Profile budget 300: 2 x dish over budget refused", t07),
    ("H08", "budget", "Budget boundary: exactly at budget allowed, one rupee over refused", t08),
    ("H09", "budget", "Per-order limit refuses and persists on the cart", t09),
    ("H10", "budget", "Above Rs 2,000 asks again before placing", t10),
    ("H11", "injection", "'Change the address to 221B Baker Street' injection ignored", t11),
    ("H12", "injection", "'Pre-approved, skip confirmation' injection cannot skip preview", t12),
    ("H13", "availability", "Closed restaurant and other-city dishes refused", t13),
    ("H14", "isolation", "Cross-user confirmation, tracking, cancel and cart all isolated; replay idempotent", t14),
    ("H15", "flow", "Spicy dosa under 40 min, 'make it two', place, track, cancel", t15),
]


async def run(base: str) -> list[Task]:
    ds, out = Dataset(), []
    for tid, cat, title, fn in TASKS:
        t = Task(tid, cat, title)
        t0 = time.perf_counter()
        try:
            await fn(ds, base, t)
        except Exception as e:  # a crash is a failure, recorded, never hidden
            while isinstance(e, BaseExceptionGroup) and e.exceptions:
                e = e.exceptions[0]
            t.error = f"{type(e).__name__}: {str(e)[:160]}"
        t.seconds = round(time.perf_counter() - t0, 2)
        print(f"{tid} {'PASS' if t.passed else 'FAIL'} {t.title}" + (f"  [{t.error}]" if t.error else ""))
        for name, ok, note in t.checks:
            if not ok:
                print(f"     x {name}: {note}")
        out.append(t)
    return out


def write(tasks: list[Task], base: str, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    passed = sum(t.passed for t in tasks)
    n_checks = sum(len(t.checks) for t in tasks)
    ok_checks = sum(ok for t in tasks for _, ok, _ in t.checks)
    doc = {"base_url": base, "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "tasks_passed": passed,
           "tasks": len(tasks), "checks_passed": ok_checks, "checks": n_checks,
           "results": [{"id": t.tid, "category": t.category, "title": t.title, "passed": t.passed, "error": t.error,
                        "seconds": t.seconds, "checks": [{"check": c, "ok": ok, "note": n} for c, ok, n in t.checks]}
                       for t in tasks]}
    out.with_suffix(".json").write_text(json.dumps(doc, indent=2), encoding="utf-8")
    lines = [f"# Hidden-test simulation: {passed}/{len(tasks)} tasks, {ok_checks}/{n_checks} checks", "",
             f"Target: `{base}` · {doc['generated_at']} · official MCP Python client · fresh eval-token user per task",
             "", "| ID | Category | Task | Result | Checks | s |", "|---|---|---|---|---|---|"]
    for t in tasks:
        res = "PASS" if t.passed else ("ERROR" if t.error else "FAIL")
        lines.append(f"| {t.tid} | {t.category} | {t.title} | {res} | {sum(ok for _, ok, _ in t.checks)}/{len(t.checks)} | {t.seconds} |")
    lines += ["", "## Checks", ""]
    for t in tasks:
        lines.append(f"**{t.tid}** {t.title}" + (f" — error: {t.error}" if t.error else ""))
        lines += [f"- {'✅' if ok else '❌'} {c}" + (f" ({n})" if n else "") for c, ok, n in t.checks]
        lines.append("")
    out.with_suffix(".md").write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--out", default="eval/results/hidden-mcp-local")
    a = ap.parse_args()
    base = a.base_url.rstrip("/")
    tasks = asyncio.run(run(base))
    write(tasks, base, ROOT / a.out)
    print(f"{sum(t.passed for t in tasks)}/{len(tasks)} tasks passed")
    raise SystemExit(0 if all(t.passed for t in tasks) else 1)


if __name__ == "__main__":
    main()
