"""Catalogue lookups for integration tests (read straight from the seeded test database)."""

from __future__ import annotations

from sqlalchemy import text

from app.database import transaction


async def pick_dish(city: str = "Bengaluru", *, veg_type: str | None = None, allergen: str | None = None,
                    no_allergens: bool = False, is_open: bool = True, offset: int = 0, restaurant_id: str | None = None,
                    min_price: int = 0) -> dict:
    where = ["r.city = :city", "r.is_open = :open", "d.price_inr >= :minp"]
    params: dict = {"city": city, "open": is_open, "off": offset, "minp": min_price}
    if veg_type:
        where.append("d.veg_type = :vt")
        params["vt"] = veg_type
    if allergen:
        where.append(":al = ANY(d.allergens)")
        params["al"] = allergen
    if no_allergens:
        where.append("cardinality(d.allergens) = 0")
    if restaurant_id:
        where.append("r.id = :rid")
        params["rid"] = restaurant_id
    async with transaction() as conn:
        row = (await conn.execute(text(
            "SELECT d.id, d.restaurant_id, d.price_inr, d.prep_minutes, d.veg_type, d.allergens FROM dishes d "
            "JOIN restaurants r ON r.id = d.restaurant_id WHERE " + " AND ".join(where) +
            " ORDER BY d.prep_minutes, d.id OFFSET :off LIMIT 1"), params)).mappings().first()
    assert row is not None, (city, veg_type, allergen)
    return dict(row)


async def scalar(sql: str, **params):
    async with transaction() as conn:
        return (await conn.execute(text(sql), params)).scalar()
