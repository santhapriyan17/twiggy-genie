"""preview_order and place_order: the confirmation transaction.

Lock order (all per-user writes use the same order, so they cannot deadlock):
  catalogue_state FOR SHARE -> carts row FOR UPDATE -> user_profiles FOR SHARE -> confirmations row FOR UPDATE
Catalogue writers take catalogue_state FOR UPDATE first, so a price, availability or restaurant change
cannot commit between our validation and our order insert; any change that committed earlier has
bumped the catalogue version and makes the confirmation stale.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.auth.service import load_profile
from app.carts.constraints import ConstraintRequest
from app.carts.service import (
    CartState,
    allergen_notes,
    apply_constraints,
    cart_lines,
    lock_cart,
    persist_cart,
)
from app.catalogue import repository as catalogue
from app.config import get_settings
from app.database import transaction
from app.domain import allergens as allergen_dict
from app.domain.errors import DomainError
from app.domain.models import CartConstraints
from app.observability.audit import audit
from app.orders import confirmations as conf
from app.orders.lifecycle import schedule_from
from app.policy import engine as policy

PREVIEW_INSTRUCTIONS = ("Show this exact preview to the user. Call place_order with confirmation_id only after the "
                        "user explicitly approves this cart. Any cart change makes this confirmation invalid.")


def _raise_violation(ev: policy.CartEvaluation) -> None:
    first = ev.first_violation()
    assert first is not None
    raise DomainError(first.code, first.message, {**first.details, "violations": ev.all_violations()})


async def preview_order(user_id: str, req: ConstraintRequest, surface: str) -> dict[str, Any]:
    s = get_settings()
    async with transaction() as conn:
        cat_v = await catalogue.catalogue_version(conn, lock="share")
        state = await lock_cart(conn, user_id)
        profile = await load_profile(conn, user_id, lock="share")
        state, warnings = await apply_constraints(conn, profile, state, req)
        if not state.quantities:
            raise DomainError("CART_EMPTY", "The cart is empty.")
        lines = await cart_lines(conn, state.quantities)
        ev = policy.evaluate_cart(profile, state.constraints, lines)
        if not ev.allowed:
            _raise_violation(ev)
        snapshot = conf.build_snapshot(profile, state.constraints, lines, ev.total_inr, ev.eta_minutes)
        snap_hash = conf.snapshot_hash(snapshot)
        await conn.execute(text("UPDATE confirmations SET status = 'REVOKED' WHERE user_id = :u AND status = 'ISSUED'"),
                           {"u": user_id})
        secret = conf.new_preview_id()
        expires = (await conn.execute(text(
            "INSERT INTO confirmations (id_hash, user_id, kind, cart_version, snapshot_hash, profile_version, "
            "catalogue_version, alias_version, total_inr, requires_reconfirmation, snapshot, expires_at) "
            "VALUES (:h, :u, 'preview', :cv, :sh, :pv, :catv, :av, :t, :rr, CAST(:snap AS jsonb), "
            "now() + make_interval(secs => :ttl)) RETURNING expires_at"),
            {"h": conf.sha256(secret), "u": user_id, "cv": state.version, "sh": snap_hash, "pv": profile.version,
             "catv": cat_v, "av": allergen_dict.get_dictionary().version, "t": ev.total_inr,
             "rr": ev.requires_reconfirmation, "snap": json.dumps(snapshot), "ttl": s.confirmation_ttl_seconds})).scalar_one()
        await audit(conn, user_id, surface, "preview_order", None, "ok",
                    {"total_inr": ev.total_inr, "requires_reconfirmation": ev.requires_reconfirmation})
        return {
            "confirmation_id": secret,
            "expires_at": expires.isoformat(),
            "restaurant": snapshot["restaurant"],
            "lines": snapshot["lines"],
            "total_inr": ev.total_inr,
            "eta_minutes": ev.eta_minutes,
            "delivery": {"address_line": profile.address_line,
                         "approximate": profile.delivery_point_source == "city_centroid"},
            "limits": ev.limits.to_dict(),
            "requires_reconfirmation": ev.requires_reconfirmation,
            "warnings": warnings + allergen_notes(lines),
            "instructions": PREVIEW_INSTRUCTIONS,
        }


async def _current_snapshot(conn: AsyncConnection, profile, state: CartState) -> tuple[dict[str, Any], bytes,
                                                                                         policy.CartEvaluation, list]:
    lines = await cart_lines(conn, state.quantities)
    ev = policy.evaluate_cart(profile, state.constraints, lines)
    if not lines:
        return {}, b"\x00" * 32, ev, lines
    snap = conf.build_snapshot(profile, state.constraints, lines, ev.total_inr, ev.eta_minutes)
    return snap, conf.snapshot_hash(snap), ev, lines


def _placed(order: Any, replay: bool) -> dict[str, Any]:
    return {"status": "PLACED", "order_id": str(order["id"]), "total_inr": order["total_inr"],
            "eta_minutes": order["eta_minutes"], "placed_at": order["placed_at"].isoformat(),
            "reconfirmation_id": None, "expires_at": None, "message": "Order placed.", "idempotent_replay": replay}


def _reconfirm(rc_id: str, expires: Any, total: int, replay: bool) -> dict[str, Any]:
    return {"status": "RECONFIRMATION_REQUIRED", "order_id": None, "total_inr": total, "eta_minutes": None,
            "placed_at": None, "reconfirmation_id": rc_id, "expires_at": expires.isoformat(),
            "message": (f"This order totals ₹{total}, above the ₹{get_settings().high_value_threshold_inr} threshold. "
                        "Ask the user to confirm again, then call place_order with reconfirmation_id."),
            "idempotent_replay": replay}


async def _replay(conn: AsyncConnection, c: Any) -> dict[str, Any]:
    if c["outcome"] == "ORDER_PLACED":
        order = (await conn.execute(text("SELECT * FROM orders WHERE id = :id"), {"id": c["outcome_order_id"]})).mappings().one()
        return _placed(order, True)
    rc = (await conn.execute(text("SELECT *, expires_at <= now() AS expired FROM confirmations WHERE id_hash = :h"),
                             {"h": c["outcome_reconfirm_hash"]})).mappings().one()
    if rc["status"] == "CONSUMED":
        order = (await conn.execute(text("SELECT * FROM orders WHERE id = :id"), {"id": rc["outcome_order_id"]})).mappings().one()
        return _placed(order, True)
    if rc["status"] == "REVOKED":
        raise DomainError("CONFIRMATION_INVALID", "This confirmation was replaced by a newer preview.")
    if rc["expired"]:
        raise DomainError("CONFIRMATION_EXPIRED", "The reconfirmation expired. Preview the order again.")
    rc_id = conf.reconfirmation_id(rc["key_id"], c["id_hash"], bytes(rc["snapshot_hash"]))
    return _reconfirm(rc_id, rc["expires_at"], rc["total_inr"], True)


async def place_order(user_id: str, confirmation_id: str, surface: str) -> dict[str, Any]:
    s = get_settings()
    h = conf.id_hash(confirmation_id)
    async with transaction() as conn:
        cat_v = await catalogue.catalogue_version(conn, lock="share")
        state = await lock_cart(conn, user_id)
        profile = await load_profile(conn, user_id, lock="share")
        c = (await conn.execute(text("SELECT *, expires_at <= now() AS expired FROM confirmations "
                                     "WHERE id_hash = :h AND user_id = :u FOR UPDATE"),
                                {"h": h, "u": user_id})).mappings().first()
        if c is None or c["status"] == "REVOKED":
            raise DomainError("CONFIRMATION_INVALID", "This confirmation ID is not valid for your current preview.")
        if c["status"] == "CONSUMED":
            return await _replay(conn, c)
        if c["expired"]:
            raise DomainError("CONFIRMATION_EXPIRED", "The confirmation expired. Preview the order again.")
        snap, snap_hash, ev, lines = await _current_snapshot(conn, profile, state)
        reason = None
        if state.version != c["cart_version"]:
            reason = "CART_CHANGED"
        elif profile.version != c["profile_version"]:
            reason = "PROFILE_CHANGED"
        elif cat_v != c["catalogue_version"]:
            reason = "CATALOGUE_CHANGED"
        elif allergen_dict.get_dictionary().version != c["alias_version"]:
            reason = "ALIAS_DICTIONARY_CHANGED"
        elif snap_hash != bytes(c["snapshot_hash"]):
            reason = "SNAPSHOT_CHANGED"
        if reason:
            raise DomainError("CONFIRMATION_STALE", "The cart, profile or menu changed after the preview. Preview again.",
                              {"reason": reason})
        if not ev.allowed:
            _raise_violation(ev)

        if c["kind"] == "preview" and c["requires_reconfirmation"]:
            kid = conf.active_kid()
            rc_id = conf.reconfirmation_id(kid, h, snap_hash)
            rc_expires = (await conn.execute(text(
                "INSERT INTO confirmations (id_hash, user_id, kind, parent_hash, key_id, cart_version, snapshot_hash, "
                "profile_version, catalogue_version, alias_version, total_inr, requires_reconfirmation, snapshot, expires_at) "
                "VALUES (:rh, :u, 'reconfirm', :ph, :kid, :cv, :sh, :pv, :catv, :av, :t, true, CAST(:snap AS jsonb), "
                "now() + make_interval(secs => :ttl)) RETURNING expires_at"),
                {"rh": conf.sha256(rc_id), "u": user_id, "ph": h, "kid": kid, "cv": c["cart_version"], "sh": snap_hash,
                 "pv": c["profile_version"], "catv": c["catalogue_version"], "av": c["alias_version"],
                 "t": c["total_inr"], "snap": json.dumps(snap), "ttl": s.reconfirmation_ttl_seconds})).scalar_one()
            await conn.execute(text("UPDATE confirmations SET status = 'CONSUMED', consumed_at = now(), "
                                    "outcome = 'RECONFIRMATION_ISSUED', outcome_reconfirm_hash = :rh WHERE id_hash = :h"),
                               {"rh": conf.sha256(rc_id), "h": h})
            await audit(conn, user_id, surface, "place_order", None, "reconfirmation_issued", {"total_inr": c["total_inr"]})
            return _reconfirm(rc_id, rc_expires, c["total_inr"], False)

        now = (await conn.execute(text("SELECT now()"))).scalar_one()
        sched = schedule_from(now, max(ln.dish.prep_minutes for ln in lines), ev.eta_minutes or 1)
        order = (await conn.execute(text(
            "INSERT INTO orders (user_id, restaurant_id, confirmation_hash, snapshot_hash, snapshot, total_inr, eta_minutes, "
            "delivery_address_line, delivery_lat, delivery_lng, delivery_point_source, placed_at, accepted_at, "
            "preparing_at, out_for_delivery_at, delivered_at) VALUES (:u, :r, :h, :sh, CAST(:snap AS jsonb), :t, :eta, "
            ":addr, :lat, :lng, :src, :p, :a, :pr, :o, :d) RETURNING *"),
            {"u": user_id, "r": lines[0].dish.restaurant.id, "h": h, "sh": snap_hash, "snap": json.dumps(snap),
             "t": ev.total_inr, "eta": ev.eta_minutes, "addr": profile.address_line, "lat": profile.delivery_lat,
             "lng": profile.delivery_lng, "src": profile.delivery_point_source, "p": sched["placed_at"],
             "a": sched["accepted_at"], "pr": sched["preparing_at"], "o": sched["out_for_delivery_at"],
             "d": sched["delivered_at"]})).mappings().one()
        for ln in lines:
            await conn.execute(text("INSERT INTO order_items (order_id, dish_id, name_snapshot, unit_price_inr, quantity) "
                                    "VALUES (:o, :d, :n, :p, :q)"),
                               {"o": order["id"], "d": ln.dish.id, "n": ln.dish.name, "p": ln.dish.price_inr, "q": ln.quantity})
        await conn.execute(text("UPDATE confirmations SET status = 'CONSUMED', consumed_at = now(), outcome = 'ORDER_PLACED', "
                                "outcome_order_id = :o WHERE id_hash = :h"), {"o": order["id"], "h": h})
        await persist_cart(conn, state, {}, CartConstraints(), None)
        await audit(conn, user_id, surface, "place_order", str(order["id"]), "ok", {"total_inr": ev.total_inr})
        return _placed(order, False)
