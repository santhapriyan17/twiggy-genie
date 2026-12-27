"""Preference memory (G2): the user's "usual", learned from their own past orders.

The usual is the restaurant they have ordered from most often (ties: the most recent), with the items of their latest
order there. Cancelled orders do not count. It is only a suggestion: Genie re-adds the items through the MCP
add_to_cart tool, so today's profile, diet, allergen, budget and open-hours rules still apply, and nothing is ordered
without the usual preview and an explicit "yes". The LLM never sees it.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from sqlalchemy import text

from app.database import transaction

HISTORY_LIMIT = 20
USUAL_RE = re.compile(
    r"\b(my usual|the usual|usual order|usual one|same as (last time|before|usual)|repeat (my )?(last |previous )?order"
    r"|order (it|that|the same) again|reorder|wahi (wala|order|jo)|phir se (wahi|same))\b")


def asks_for_usual(text_: str) -> bool:
    return bool(USUAL_RE.search(text_.lower()))


async def usual_order(user_id: str) -> dict[str, Any] | None:
    async with transaction() as conn:
        orders = (await conn.execute(text(
            "SELECT o.id, o.restaurant_id, r.name AS restaurant_name FROM orders o "
            "JOIN restaurants r ON r.id = o.restaurant_id "
            "WHERE o.user_id = :u AND o.cancelled_at IS NULL ORDER BY o.placed_at DESC LIMIT :n"),
            {"u": user_id, "n": HISTORY_LIMIT})).mappings().all()
        if not orders:
            return None
        counts = Counter(o["restaurant_id"] for o in orders)
        best = max(counts.values())
        latest = next(o for o in orders if counts[o["restaurant_id"]] == best)  # newest first, so ties -> most recent
        items = (await conn.execute(text(
            "SELECT dish_id, name_snapshot, quantity, unit_price_inr FROM order_items WHERE order_id = :o ORDER BY dish_id"),
            {"o": latest["id"]})).mappings().all()
    return {
        "restaurant_id": latest["restaurant_id"],
        "restaurant_name": latest["restaurant_name"],
        "times_ordered": best,
        "items": [{"dish_id": i["dish_id"], "name": i["name_snapshot"], "quantity": i["quantity"]} for i in items],
        "last_total_inr": sum(i["unit_price_inr"] * i["quantity"] for i in items),
    }


def public(usual: dict[str, Any] | None) -> dict[str, Any] | None:
    """What the web app may show: names and quantities, no internal ids."""
    if usual is None:
        return None
    return {"restaurant_name": usual["restaurant_name"], "times_ordered": usual["times_ordered"],
            "items": [{"name": i["name"], "quantity": i["quantity"]} for i in usual["items"]],
            "last_total_inr": usual["last_total_inr"]}
