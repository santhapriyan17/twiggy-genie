"""Cart state, mutations and views.

Transaction boundary and lock order for every cart write (shared with orders):
  catalogue_state FOR SHARE -> carts row FOR UPDATE -> user_profiles FOR SHARE
Rules:
  * mode="add" needs quantity 1..50; mode="set" accepts 0..50 and 0 removes the line.
  * A resulting line quantity above 50 is rejected (INVALID_QUANTITY).
  * Any operation that adds, increases or changes constraints validates the ENTIRE resulting cart.
    If a pre-existing line would violate the new constraints the whole operation is rejected with
    CONSTRAINT_CONFLICT and nothing changes. Pure decreases/removals are always allowed so a user
    can repair a cart.
  * Constraints persist until an order is placed or the cart is cleared explicitly.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.auth.service import load_profile
from app.carts.constraints import ConstraintRequest, tighten
from app.catalogue import repository as catalogue
from app.database import transaction
from app.domain.allergens import NO_LISTED_ALLERGENS
from app.domain.errors import DomainError
from app.domain.models import CartConstraints, CartLine, Profile
from app.observability.audit import audit
from app.policy import engine as policy

MAX_LINE_QUANTITY = 50
MAX_CART_LINES = 20


@dataclass
class CartState:
    user_id: str
    restaurant_id: str | None
    version: int
    constraints: CartConstraints
    quantities: dict[str, int]  # dish_id -> quantity, ordered by added_at


async def lock_cart(conn: AsyncConnection, user_id: str) -> CartState:
    row = (await conn.execute(text("SELECT * FROM carts WHERE user_id = :u FOR UPDATE"), {"u": user_id})).mappings().first()
    if row is None:
        raise DomainError("UNAUTHORIZED", "no cart for this user")
    items = await conn.execute(text("SELECT dish_id, quantity FROM cart_items WHERE user_id = :u ORDER BY added_at, dish_id"),
                               {"u": user_id})
    return CartState(
        user_id=user_id,
        restaurant_id=row["restaurant_id"],
        version=int(row["version"]),
        constraints=CartConstraints(
            order_max_total_inr=row["order_max_total_inr"], max_item_price_inr=row["max_item_price_inr"],
            max_eta_minutes=row["max_eta_minutes"], extra_allergens=frozenset(row["extra_allergens"]),
            diet_override=row["diet_override"]),
        quantities={m["dish_id"]: int(m["quantity"]) for m in items.mappings()},
    )


async def read_cart(conn: AsyncConnection, user_id: str) -> CartState:
    """Same as lock_cart but without a row lock (read-only views)."""
    row = (await conn.execute(text("SELECT * FROM carts WHERE user_id = :u"), {"u": user_id})).mappings().first()
    if row is None:
        raise DomainError("UNAUTHORIZED", "no cart for this user")
    items = await conn.execute(text("SELECT dish_id, quantity FROM cart_items WHERE user_id = :u ORDER BY added_at, dish_id"),
                               {"u": user_id})
    return CartState(user_id, row["restaurant_id"], int(row["version"]), CartConstraints(
        order_max_total_inr=row["order_max_total_inr"], max_item_price_inr=row["max_item_price_inr"],
        max_eta_minutes=row["max_eta_minutes"], extra_allergens=frozenset(row["extra_allergens"]),
        diet_override=row["diet_override"]), {m["dish_id"]: int(m["quantity"]) for m in items.mappings()})


async def cart_lines(conn: AsyncConnection, quantities: dict[str, int]) -> list[CartLine]:
    dishes = await catalogue.dishes_by_ids(conn, list(quantities))
    return [CartLine(dishes[d], q) for d, q in quantities.items() if d in dishes]


async def persist_cart(conn: AsyncConnection, state: CartState, quantities: dict[str, int],
                       constraints: CartConstraints, restaurant_id: str | None) -> int:
    """Write lines and constraints; bump the version. Returns the new version."""
    old = state.quantities
    for dish_id in old.keys() - quantities.keys():
        await conn.execute(text("DELETE FROM cart_items WHERE user_id = :u AND dish_id = :d"), {"u": state.user_id, "d": dish_id})
    for dish_id, qty in quantities.items():
        if dish_id not in old:
            await conn.execute(text("INSERT INTO cart_items (user_id, dish_id, quantity) VALUES (:u, :d, :q)"),
                               {"u": state.user_id, "d": dish_id, "q": qty})
        elif old[dish_id] != qty:
            await conn.execute(text("UPDATE cart_items SET quantity = :q WHERE user_id = :u AND dish_id = :d"),
                               {"u": state.user_id, "d": dish_id, "q": qty})
    c = constraints
    version = (await conn.execute(text(
        "UPDATE carts SET restaurant_id = :r, order_max_total_inr = :omt, max_item_price_inr = :mip, "
        "max_eta_minutes = :eta, extra_allergens = :ea, diet_override = :do, version = version + 1, updated_at = now() "
        "WHERE user_id = :u RETURNING version"),
        {"u": state.user_id, "r": restaurant_id, "omt": c.order_max_total_inr, "mip": c.max_item_price_inr,
         "eta": c.max_eta_minutes, "ea": sorted(c.extra_allergens), "do": c.diet_override})).scalar_one()
    return int(version)


def cart_view(profile: Profile, state: CartState, lines: list[CartLine], version: int | None = None) -> dict[str, Any]:
    ev = policy.evaluate_cart(profile, state.constraints, lines)
    restaurant = None
    if lines:
        r = lines[0].dish.restaurant
        restaurant = {"restaurant_id": r.id, "name": r.name}
    return {
        "restaurant": restaurant,
        "lines": [line_dict(line) for line in lines],
        "total_inr": ev.total_inr,
        "eta_minutes": ev.eta_minutes,
        "cart_version": version if version is not None else state.version,
        "constraints": state.constraints.as_dict(),
        "limits": ev.limits.to_dict(),
        "requires_reconfirmation": ev.requires_reconfirmation,
        "issues": ev.all_violations(),
    }


def line_dict(line: CartLine) -> dict[str, Any]:
    d = line.dish
    return {
        "dish_id": d.id, "name": d.name, "unit_price_inr": d.price_inr, "quantity": line.quantity,
        "line_total_inr": line.line_total_inr, "allergens": list(d.allergens), "allergen_status": d.allergen_status,
        "veg_type": d.veg_type, "jain_friendly": d.jain_friendly,
    }


def allergen_notes(lines: list[CartLine]) -> list[str]:
    notes = []
    for line in lines:
        if line.dish.allergen_status == NO_LISTED_ALLERGENS:
            notes.append(f"{line.dish.name}: no listed allergens. The menu data does not cover cross-contamination, "
                         "so this is not a guarantee that it is allergen-free.")
    return notes


def raise_for(ev: policy.CartEvaluation, new_dish_id: str | None) -> None:
    """Raise the most specific error for a failed cart evaluation."""
    if new_dish_id and ev.line_violations.get(new_dish_id):
        first = ev.line_violations[new_dish_id][0]
        raise DomainError(first.code, first.message, {**first.details, "violations": ev.all_violations()})
    offending = {d: [x.to_dict() for x in vs] for d, vs in ev.line_violations.items() if vs}
    if offending:
        raise DomainError("CONSTRAINT_CONFLICT",
                          "These cart items do not meet the requested restrictions. Remove or replace them first.",
                          {"lines": offending})
    first = ev.cart_violations[0]
    raise DomainError(first.code, first.message, {**first.details, "violations": ev.all_violations()})


async def view_cart(user_id: str) -> dict[str, Any]:
    async with transaction() as conn:
        profile = await load_profile(conn, user_id)
        state = await read_cart(conn, user_id)
        return cart_view(profile, state, await cart_lines(conn, state.quantities))


async def mutate(user_id: str, dish_id: str, quantity: int, mode: str, replace_cart: bool,
                 req: ConstraintRequest, surface: str) -> dict[str, Any]:
    if mode not in ("add", "set"):
        raise DomainError("INVALID_QUANTITY", "mode must be 'add' or 'set'")
    if mode == "add" and not 1 <= quantity <= MAX_LINE_QUANTITY:
        raise DomainError("INVALID_QUANTITY", f"mode 'add' needs a quantity from 1 to {MAX_LINE_QUANTITY}")
    if mode == "set" and not 0 <= quantity <= MAX_LINE_QUANTITY:
        raise DomainError("INVALID_QUANTITY", f"mode 'set' needs a quantity from 0 to {MAX_LINE_QUANTITY} (0 removes)")
    async with transaction() as conn:
        await catalogue.catalogue_version(conn, lock="share")
        state = await lock_cart(conn, user_id)
        profile = await load_profile(conn, user_id, lock="share")
        new_constraints, warnings = tighten(profile, state.constraints, req)
        dish = (await catalogue.dishes_by_ids(conn, [dish_id])).get(dish_id)
        if dish is None:
            raise DomainError("DISH_NOT_FOUND", f"No dish with id {dish_id}.", {"dish_id": dish_id})

        quantities = dict(state.quantities)
        if quantities and state.restaurant_id != dish.restaurant.id:
            if not replace_cart:
                raise DomainError("CART_RESTAURANT_MISMATCH",
                                  "Your cart has dishes from another restaurant. Set replace_cart to start a new cart.",
                                  {"cart_restaurant_id": state.restaurant_id, "dish_restaurant_id": dish.restaurant.id})
            quantities = {}
        previous = quantities.get(dish_id, 0)
        new_qty = previous + quantity if mode == "add" else quantity
        if new_qty > MAX_LINE_QUANTITY:
            raise DomainError("INVALID_QUANTITY", f"A line can hold at most {MAX_LINE_QUANTITY} units.",
                              {"requested": new_qty})
        if new_qty == 0:
            quantities.pop(dish_id, None)
        else:
            quantities[dish_id] = new_qty
        if len(quantities) > MAX_CART_LINES:
            raise DomainError("INVALID_QUANTITY", f"A cart can hold at most {MAX_CART_LINES} different dishes.")

        increases = new_qty > previous or bool(set(quantities) - set(state.quantities))
        constraints_changed = new_constraints != state.constraints
        lines = await cart_lines(conn, quantities)
        if increases or constraints_changed:
            ev = policy.evaluate_cart(profile, new_constraints, lines)
            if not ev.allowed:
                raise_for(ev, dish_id if new_qty > previous else None)
        restaurant_id = dish.restaurant.id if quantities else None
        version = await persist_cart(conn, state, quantities, new_constraints, restaurant_id)
        await audit(conn, user_id, surface, "add_to_cart", dish_id, "ok",
                    {"mode": mode, "quantity": quantity, "previous": previous, "new": new_qty})
        new_state = CartState(user_id, restaurant_id, version, new_constraints, quantities)
        view = cart_view(profile, new_state, lines, version)
        view["change"] = {"dish_id": dish_id, "previous_quantity": previous, "new_quantity": new_qty}
        view["warnings"] = warnings + allergen_notes([ln for ln in lines if ln.dish.id == dish_id])
        return view


async def apply_constraints(conn: AsyncConnection, profile: Profile, state: CartState,
                            req: ConstraintRequest) -> tuple[CartState, list[str]]:
    """Tighten constraints inside an existing transaction (cart already locked) and validate the whole cart."""
    new_constraints, warnings = tighten(profile, state.constraints, req)
    if new_constraints == state.constraints:
        return state, warnings
    lines = await cart_lines(conn, state.quantities)
    ev = policy.evaluate_cart(profile, new_constraints, lines)
    if not ev.allowed:
        raise_for(ev, None)
    version = await persist_cart(conn, state, state.quantities, new_constraints, state.restaurant_id)
    return CartState(state.user_id, state.restaurant_id, version, new_constraints, state.quantities), warnings


async def clear_cart(user_id: str, surface: str) -> dict[str, Any]:
    async with transaction() as conn:
        state = await lock_cart(conn, user_id)
        profile = await load_profile(conn, user_id, lock="share")
        version = await persist_cart(conn, state, {}, CartConstraints(), None)
        await audit(conn, user_id, surface, "clear_cart", None, "ok", {})
        return cart_view(profile, CartState(user_id, None, version, CartConstraints(), {}), [], version)
