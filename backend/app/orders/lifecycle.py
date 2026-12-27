"""Order lifecycle simulator, tracking and cancellation.

The full schedule is computed once at placement and stored; status is derived from the database clock
(now()). Nothing runs in the background, so nothing can race a cancellation. Offsets (seconds,
multiplied by SIM_TIME_SCALE):
  ACCEPTED          +30
  PREPARING         +60
  OUT_FOR_DELIVERY  +max(90, 60 * max prep minutes)
  DELIVERED         +max(OUT_FOR_DELIVERY offset + 30, 60 * ETA minutes)
PREPARING and the stages after it are pushed back so PREPARING is at least CANCEL_WINDOW_SECONDS (real time,
default 120) after placement. Cancellation is allowed only while status is PLACED or ACCEPTED (before preparing_at); a DB CHECK
enforces the same rule.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.config import get_settings
from app.database import transaction
from app.domain.errors import DomainError
from app.observability.audit import audit

ACCEPT_OFFSET_S = 30
PREPARE_OFFSET_S = 60
MIN_OUT_OFFSET_S = 90
DELIVER_AFTER_OUT_S = 30
STATES = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")


def schedule_from(now: datetime, max_prep_minutes: int, eta_minutes: int) -> dict[str, datetime]:
    s = get_settings()
    k = s.sim_time_scale
    out_s = max(MIN_OUT_OFFSET_S, 60 * max_prep_minutes)
    deliver_s = max(out_s + DELIVER_AFTER_OUT_S, 60 * eta_minutes)
    # PREPARING (the end of the cancel window) never comes sooner than cancel_window_seconds of real time;
    # the later stages shift by the same amount so their order and gaps are unchanged.
    shift = max(0.0, s.cancel_window_seconds - PREPARE_OFFSET_S * k)
    return {
        "placed_at": now,
        "accepted_at": now + timedelta(seconds=ACCEPT_OFFSET_S * k),
        "preparing_at": now + timedelta(seconds=PREPARE_OFFSET_S * k + shift),
        "out_for_delivery_at": now + timedelta(seconds=out_s * k + shift),
        "delivered_at": now + timedelta(seconds=deliver_s * k + shift),
    }


def status_at(row: Any, now: datetime) -> tuple[str, list[dict[str, Any]]]:
    times = [("PLACED", row["placed_at"]), ("ACCEPTED", row["accepted_at"]), ("PREPARING", row["preparing_at"]),
             ("OUT_FOR_DELIVERY", row["out_for_delivery_at"]), ("DELIVERED", row["delivered_at"])]
    cancelled = row["cancelled_at"]
    horizon = min(now, cancelled) if cancelled and cancelled <= now else now
    timeline = [{"status": s, "at": t.isoformat()} for s, t in times if t <= horizon]
    if cancelled and cancelled <= now:
        timeline.append({"status": "CANCELLED", "at": cancelled.isoformat()})
        return "CANCELLED", timeline
    return timeline[-1]["status"], timeline


def _uuid(order_id: str) -> str:
    try:
        return str(uuid.UUID(str(order_id)))
    except (ValueError, AttributeError, TypeError):
        raise DomainError("ORDER_NOT_FOUND", "No such order.") from None


async def _order_row(conn: AsyncConnection, user_id: str, order_id: str, lock: bool) -> Any:
    row = (await conn.execute(text("SELECT * FROM orders WHERE id = :id AND user_id = :u" + (" FOR UPDATE" if lock else "")),
                              {"id": _uuid(order_id), "u": user_id})).mappings().first()
    if row is None:
        raise DomainError("ORDER_NOT_FOUND", "No such order.")
    return row


async def _items(conn: AsyncConnection, order_id: Any) -> list[dict[str, Any]]:
    rows = await conn.execute(text("SELECT dish_id, name_snapshot, unit_price_inr, quantity FROM order_items "
                                   "WHERE order_id = :o ORDER BY dish_id"), {"o": order_id})
    return [{"dish_id": m["dish_id"], "name": m["name_snapshot"], "unit_price_inr": m["unit_price_inr"],
             "quantity": m["quantity"], "line_total_inr": m["unit_price_inr"] * m["quantity"]} for m in rows.mappings()]


def order_view(row: Any, items: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    status, timeline = status_at(row, now)
    return {
        "order_id": str(row["id"]),
        "status": status,
        "timeline": timeline,
        "restaurant_id": row["restaurant_id"],
        "items": items,
        "total_inr": row["total_inr"],
        "eta_minutes": row["eta_minutes"],
        "placed_at": row["placed_at"].isoformat(),
        "expected_delivery_at": row["delivered_at"].isoformat(),
        "delivery": {"address_line": row["delivery_address_line"], "source": row["delivery_point_source"]},
        "cancellable": status in ("PLACED", "ACCEPTED"),
    }


async def track_order(user_id: str, order_id: str) -> dict[str, Any]:
    async with transaction() as conn:
        row = await _order_row(conn, user_id, order_id, lock=False)
        now = (await conn.execute(text("SELECT now()"))).scalar_one()
        return order_view(row, await _items(conn, row["id"]), now)


FINAL_STATES = ("DELIVERED", "CANCELLED")
LIVE_POLL_SECONDS = 2.0
LIVE_MAX_SECONDS = 1800.0
LIVE_HEARTBEAT_SECONDS = 15.0


async def status_events(user_id: str, order_id: str, first: dict[str, Any], poll_s: float = LIVE_POLL_SECONDS,
                        max_s: float = LIVE_MAX_SECONDS) -> AsyncIterator[dict[str, Any]]:
    """Live tracking events: the current status, then one event per change, ending at a final state or after max_s.
    Each poll is its own short read; no connection is held between polls. A `ping` keeps idle proxies open."""
    loop = asyncio.get_running_loop()
    started = last_beat = loop.time()
    last = first["status"]
    yield {"type": "status", "order_id": first["order_id"], "status": last, "at": first["timeline"][-1]["at"]}
    while last not in FINAL_STATES and loop.time() - started < max_s:
        await asyncio.sleep(poll_s)
        view = await track_order(user_id, order_id)
        if view["status"] != last:
            last = view["status"]
            last_beat = loop.time()
            yield {"type": "status", "order_id": view["order_id"], "status": last, "at": view["timeline"][-1]["at"]}
        elif loop.time() - last_beat >= LIVE_HEARTBEAT_SECONDS:
            last_beat = loop.time()
            yield {"type": "ping"}
    yield {"type": "end", "status": last}


async def list_orders(user_id: str) -> list[dict[str, Any]]:
    async with transaction() as conn:
        now = (await conn.execute(text("SELECT now()"))).scalar_one()
        rows = (await conn.execute(text("SELECT * FROM orders WHERE user_id = :u ORDER BY placed_at DESC"),
                                   {"u": user_id})).mappings().all()
        return [order_view(r, await _items(conn, r["id"]), now) for r in rows]


async def cancel_order(user_id: str, order_id: str, reason: str | None, surface: str) -> dict[str, Any]:
    async with transaction() as conn:
        row = await _order_row(conn, user_id, order_id, lock=True)
        now = (await conn.execute(text("SELECT now()"))).scalar_one()
        if row["cancelled_at"] is not None:
            return {"order_id": str(row["id"]), "status": "CANCELLED", "cancelled_at": row["cancelled_at"].isoformat(),
                    "already_cancelled": True}
        if now >= row["preparing_at"]:
            status, _ = status_at(row, now)
            raise DomainError("NOT_CANCELLABLE", f"The order is already {status} and can no longer be cancelled.",
                              {"status": status})
        await conn.execute(text("UPDATE orders SET cancelled_at = now(), cancel_reason = :r WHERE id = :id"),
                           {"id": row["id"], "r": (reason or "")[:200] or None})
        await audit(conn, user_id, surface, "cancel_order", str(row["id"]), "ok", {})
        return {"order_id": str(row["id"]), "status": "CANCELLED", "cancelled_at": now.isoformat(),
                "already_cancelled": False}
