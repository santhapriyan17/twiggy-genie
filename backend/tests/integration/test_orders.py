import asyncio

import pytest
from sqlalchemy import text

from app.auth import service as auth
from app.carts import service as carts
from app.carts.constraints import ConstraintRequest
from app.catalogue import admin
from app.database import transaction
from app.domain.errors import DomainError
from app.orders import lifecycle, placement

from .helpers import pick_dish, scalar

NO = ConstraintRequest()


async def cart_with(uid, dish, qty=1):
    await carts.mutate(uid, dish["id"], qty, "add", True, NO, "rest")


async def preview(uid, req=NO):
    return await placement.preview_order(uid, req, "rest")


async def place(uid, cid):
    return await placement.place_order(uid, cid, "rest")


async def expire(cid_prefix_user: str):
    async with transaction() as conn:
        await conn.execute(text("UPDATE confirmations SET expires_at = now() - interval '1 second' "
                                "WHERE user_id = :u AND status = 'ISSUED'"), {"u": cid_prefix_user})


async def test_empty_cart_preview_rejected(user):
    uid, _ = await user()
    with pytest.raises(DomainError) as e:
        await preview(uid)
    assert e.value.code == "CART_EMPTY"


async def test_place_and_replay_is_idempotent(user):
    uid, _ = await user()
    d = await pick_dish()
    await cart_with(uid, d, 2)
    p = await preview(uid)
    first = await place(uid, p["confirmation_id"])
    assert first["status"] == "PLACED" and not first["idempotent_replay"]
    again = await place(uid, p["confirmation_id"])
    assert again["order_id"] == first["order_id"] and again["idempotent_replay"]
    assert await scalar("SELECT count(*) FROM orders WHERE user_id = :u", u=uid) == 1
    assert (await carts.view_cart(uid))["lines"] == []


async def test_new_preview_revokes_old(user):
    uid, _ = await user()
    d = await pick_dish()
    await cart_with(uid, d)
    old = await preview(uid)
    new = await preview(uid)
    with pytest.raises(DomainError) as e:
        await place(uid, old["confirmation_id"])
    assert e.value.code == "CONFIRMATION_INVALID"
    assert (await place(uid, new["confirmation_id"]))["status"] == "PLACED"


async def test_cart_change_makes_confirmation_stale(user):
    uid, _ = await user()
    d = await pick_dish()
    await cart_with(uid, d)
    p = await preview(uid)
    await carts.mutate(uid, d["id"], 1, "add", False, NO, "rest")
    with pytest.raises(DomainError) as e:
        await place(uid, p["confirmation_id"])
    assert e.value.code == "CONFIRMATION_STALE" and e.value.details["reason"] == "CART_CHANGED"


async def test_profile_change_makes_confirmation_stale(user):
    uid, _ = await user()
    d = await pick_dish(no_allergens=True)
    await cart_with(uid, d)
    p = await preview(uid)
    await auth.update_profile(uid, {"allergens": ["peanut"]})
    with pytest.raises(DomainError) as e:
        await place(uid, p["confirmation_id"])
    assert e.value.details["reason"] == "PROFILE_CHANGED"


async def test_catalogue_change_makes_confirmation_stale(user):
    uid, _ = await user()
    d = await pick_dish(offset=3)
    await cart_with(uid, d)
    p = await preview(uid)
    await admin.set_dish_price(d["id"], d["price_inr"] + 1)
    try:
        with pytest.raises(DomainError) as e:
            await place(uid, p["confirmation_id"])
        assert e.value.details["reason"] == "CATALOGUE_CHANGED"
    finally:
        await admin.set_dish_price(d["id"], d["price_inr"])


async def test_expired_confirmation(user):
    uid, _ = await user()
    await cart_with(uid, await pick_dish())
    p = await preview(uid)
    await expire(uid)
    with pytest.raises(DomainError) as e:
        await place(uid, p["confirmation_id"])
    assert e.value.code == "CONFIRMATION_EXPIRED"


async def test_foreign_confirmation_is_invalid(user):
    a, _ = await user()
    b, _ = await user()
    await cart_with(a, await pick_dish())
    p = await preview(a)
    with pytest.raises(DomainError) as e:
        await place(b, p["confirmation_id"])
    assert e.value.code == "CONFIRMATION_INVALID"


async def high_value_cart(uid):
    d = await pick_dish(min_price=300)
    qty = 2000 // d["price_inr"] + 1
    await cart_with(uid, d, qty)
    return d, qty


async def test_high_value_needs_reconfirmation(user):
    uid, _ = await user()
    await high_value_cart(uid)
    p = await preview(uid)
    assert p["requires_reconfirmation"]
    r1 = await place(uid, p["confirmation_id"])
    assert r1["status"] == "RECONFIRMATION_REQUIRED" and r1["reconfirmation_id"].startswith("rc_v1_")
    assert await scalar("SELECT count(*) FROM orders WHERE user_id = :u", u=uid) == 0
    replay = await place(uid, p["confirmation_id"])
    assert replay["reconfirmation_id"] == r1["reconfirmation_id"] and replay["idempotent_replay"]
    placed = await place(uid, r1["reconfirmation_id"])
    assert placed["status"] == "PLACED"
    assert (await place(uid, r1["reconfirmation_id"]))["order_id"] == placed["order_id"]
    assert (await place(uid, p["confirmation_id"]))["order_id"] == placed["order_id"]
    assert await scalar("SELECT count(*) FROM orders WHERE user_id = :u", u=uid) == 1


async def test_expired_reconfirmation_is_never_renewed(user):
    uid, _ = await user()
    await high_value_cart(uid)
    p = await preview(uid)
    r1 = await place(uid, p["confirmation_id"])
    await expire(uid)
    for cid in (r1["reconfirmation_id"], p["confirmation_id"]):
        with pytest.raises(DomainError) as e:
            await place(uid, cid)
        assert e.value.code == "CONFIRMATION_EXPIRED"
    assert await scalar("SELECT count(*) FROM confirmations WHERE user_id = :u AND kind = 'reconfirm'", u=uid) == 1


async def test_cart_change_after_reconfirmation_is_stale(user):
    uid, _ = await user()
    d, _ = await high_value_cart(uid)
    p = await preview(uid)
    r1 = await place(uid, p["confirmation_id"])
    await carts.mutate(uid, d["id"], 1, "add", False, NO, "rest")
    with pytest.raises(DomainError) as e:
        await place(uid, r1["reconfirmation_id"])
    assert e.value.code == "CONFIRMATION_STALE"


async def test_concurrent_place_creates_one_order(user):
    uid, _ = await user()
    await cart_with(uid, await pick_dish())
    p = await preview(uid)
    results = await asyncio.gather(*[place(uid, p["confirmation_id"]) for _ in range(8)], return_exceptions=True)
    ok = [r for r in results if isinstance(r, dict)]
    assert len({r["order_id"] for r in ok}) == 1 and len(ok) == 8
    assert sum(not r["idempotent_replay"] for r in ok) == 1
    assert await scalar("SELECT count(*) FROM orders WHERE user_id = :u", u=uid) == 1


async def test_order_snapshot_is_immutable_against_catalogue_and_profile(user):
    uid, _ = await user()
    d = await pick_dish(offset=5)
    await cart_with(uid, d)
    order = await place(uid, (await preview(uid))["confirmation_id"])
    await admin.set_dish_price(d["id"], d["price_inr"] + 50)
    await auth.update_profile(uid, {"address_line": "Somewhere else entirely, Bengaluru"})
    try:
        t = await lifecycle.track_order(uid, order["order_id"])
        assert t["items"][0]["unit_price_inr"] == d["price_inr"]
        assert t["delivery"]["address_line"] != "Somewhere else entirely, Bengaluru"
    finally:
        await admin.set_dish_price(d["id"], d["price_inr"])


async def test_cancel_window_and_idempotency(user):
    uid, _ = await user()
    await cart_with(uid, await pick_dish())
    order = await place(uid, (await preview(uid))["confirmation_id"])
    c1 = await lifecycle.cancel_order(uid, order["order_id"], None, "rest")
    c2 = await lifecycle.cancel_order(uid, order["order_id"], None, "rest")
    assert c1["status"] == c2["status"] == "CANCELLED" and c2["already_cancelled"]

    await cart_with(uid, await pick_dish())
    late = await place(uid, (await preview(uid))["confirmation_id"])
    async with transaction() as conn:
        await conn.execute(text("UPDATE orders SET placed_at = now() - interval '2 hour', accepted_at = now() - interval '90 minutes', "
                                "preparing_at = now() - interval '1 hour', out_for_delivery_at = now() + interval '1 hour', "
                                "delivered_at = now() + interval '2 hour' WHERE id = :o"), {"o": late["order_id"]})
    with pytest.raises(DomainError) as e:
        await lifecycle.cancel_order(uid, late["order_id"], None, "rest")
    assert e.value.code == "NOT_CANCELLABLE"


async def test_orders_are_private(user):
    a, _ = await user()
    b, _ = await user()
    await cart_with(a, await pick_dish())
    order = await place(a, (await preview(a))["confirmation_id"])
    with pytest.raises(DomainError) as e:
        await lifecycle.track_order(b, order["order_id"])
    assert e.value.code == "ORDER_NOT_FOUND"
    with pytest.raises(DomainError):
        await lifecycle.cancel_order(b, order["order_id"], None, "rest")


async def test_catalogue_lock_serialises_admin_change_and_placement(user):
    """A price change cannot slip between validation and order insert: both take the catalogue row lock."""
    uid, _ = await user()
    d = await pick_dish(offset=7)
    await cart_with(uid, d)
    p = await preview(uid)
    results = await asyncio.gather(place(uid, p["confirmation_id"]), admin.set_dish_price(d["id"], d["price_inr"] + 9),
                                   return_exceptions=True)
    try:
        placed = results[0]
        if isinstance(placed, dict):
            price = await scalar("SELECT unit_price_inr FROM order_items oi JOIN orders o ON o.id = oi.order_id "
                                 "WHERE o.id = :o", o=placed["order_id"])
            assert price == d["price_inr"]  # placed before the change, at the previewed price
        else:
            assert isinstance(placed, DomainError) and placed.code == "CONFIRMATION_STALE"
    finally:
        await admin.set_dish_price(d["id"], d["price_inr"])
