"""Catalogue changes (operator-only). Each change takes catalogue_state FOR UPDATE first, which waits for
in-flight previews/placements (they hold FOR SHARE) and blocks new ones until commit. The DB trigger bumps
the catalogue version, so earlier previews become stale."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text

from app.catalogue import repository as catalogue
from app.database import transaction
from app.domain.errors import DomainError
from app.observability.audit import audit


async def set_restaurant_open(restaurant_id: str, is_open: bool) -> dict[str, Any]:
    async with transaction() as conn:
        await catalogue.catalogue_version(conn, lock="update")
        row = (await conn.execute(text("UPDATE restaurants SET is_open = :o WHERE id = :id RETURNING id, is_open"),
                                  {"o": is_open, "id": restaurant_id})).mappings().first()
        if row is None:
            raise DomainError("RESTAURANT_NOT_FOUND", f"No restaurant with id {restaurant_id}.")
        version = await catalogue.catalogue_version(conn)
        await audit(conn, None, "admin", "set_restaurant_open", restaurant_id, "ok", {"is_open": is_open})
        return {"restaurant_id": row["id"], "is_open": row["is_open"], "catalogue_version": version}


async def set_dish_price(dish_id: str, price_inr: int) -> dict[str, Any]:
    if price_inr <= 0:
        raise DomainError("INVALID_REQUEST", "price must be positive")
    async with transaction() as conn:
        await catalogue.catalogue_version(conn, lock="update")
        row = (await conn.execute(text("UPDATE dishes SET price_inr = :p WHERE id = :id RETURNING id, price_inr"),
                                  {"p": price_inr, "id": dish_id})).mappings().first()
        if row is None:
            raise DomainError("DISH_NOT_FOUND", f"No dish with id {dish_id}.")
        version = await catalogue.catalogue_version(conn)
        await audit(conn, None, "admin", "set_dish_price", dish_id, "ok", {"price_inr": price_inr})
        return {"dish_id": row["id"], "price_inr": row["price_inr"], "catalogue_version": version}
