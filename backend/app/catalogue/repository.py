"""SQL access to the catalogue. Raw descriptions are never selected here."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.domain.models import Dish, Restaurant

_DISH_COLUMNS = """
  d.id, d.name, d.base_name, d.variant, d.veg_type, d.jain_friendly, d.spice_level, d.allergens,
  d.allergen_status, d.price_inr, d.prep_minutes, d.rating,
  r.id AS r_id, r.name AS r_name, r.city AS r_city, r.cuisine AS r_cuisine,
  r.safe_description AS r_safe_description, r.lat AS r_lat, r.lng AS r_lng, r.rating AS r_rating,
  r.open_hours AS r_open_hours, r.is_open AS r_is_open, r.price_band AS r_price_band
"""

_RESTAURANT_COLUMNS = "id, name, city, cuisine, safe_description, lat, lng, rating, open_hours, is_open, price_band"


def _restaurant(m: Any, prefix: str = "") -> Restaurant:
    g = (lambda k: m[prefix + k]) if prefix else (lambda k: m[k])
    return Restaurant(
        id=g("id"), name=g("name"), city=g("city"), cuisine=g("cuisine"), safe_description=g("safe_description"),
        lat=float(g("lat")), lng=float(g("lng")), rating=float(g("rating")), open_hours=g("open_hours"),
        is_open=bool(g("is_open")), price_band=int(g("price_band")),
    )


def _dish(m: Any) -> Dish:
    return Dish(
        id=m["id"], restaurant=_restaurant(m, "r_"), name=m["name"], base_name=m["base_name"], variant=m["variant"],
        veg_type=m["veg_type"], jain_friendly=bool(m["jain_friendly"]), spice_level=int(m["spice_level"]),
        allergens=tuple(m["allergens"]), allergen_status=m["allergen_status"], price_inr=int(m["price_inr"]),
        prep_minutes=int(m["prep_minutes"]), rating=float(m["rating"]),
    )


async def dishes_in_city(conn: AsyncConnection, city: str) -> list[Dish]:
    rows = await conn.execute(
        text(f"SELECT {_DISH_COLUMNS} FROM dishes d JOIN restaurants r ON r.id = d.restaurant_id "
             "WHERE r.city = :city ORDER BY d.id"), {"city": city})
    return [_dish(m) for m in rows.mappings()]


async def dishes_of_restaurant(conn: AsyncConnection, restaurant_id: str) -> list[Dish]:
    rows = await conn.execute(
        text(f"SELECT {_DISH_COLUMNS} FROM dishes d JOIN restaurants r ON r.id = d.restaurant_id "
             "WHERE r.id = :rid ORDER BY d.id"), {"rid": restaurant_id})
    return [_dish(m) for m in rows.mappings()]


async def dishes_by_ids(conn: AsyncConnection, dish_ids: list[str]) -> dict[str, Dish]:
    if not dish_ids:
        return {}
    rows = await conn.execute(
        text(f"SELECT {_DISH_COLUMNS} FROM dishes d JOIN restaurants r ON r.id = d.restaurant_id "
             "WHERE d.id = ANY(:ids)"), {"ids": list(dish_ids)})
    return {m["id"]: _dish(m) for m in rows.mappings()}


async def get_restaurant(conn: AsyncConnection, restaurant_id: str) -> Restaurant | None:
    row = (await conn.execute(text(f"SELECT {_RESTAURANT_COLUMNS} FROM restaurants WHERE id = :id"),
                              {"id": restaurant_id})).mappings().first()
    return _restaurant(row) if row else None


async def restaurants_in_city(conn: AsyncConnection, city: str) -> list[Restaurant]:
    rows = await conn.execute(text(f"SELECT {_RESTAURANT_COLUMNS} FROM restaurants WHERE city = :city ORDER BY id"),
                              {"city": city})
    return [_restaurant(m) for m in rows.mappings()]


async def catalogue_version(conn: AsyncConnection, lock: str | None = None) -> int:
    """Read the catalogue version. lock='share' blocks concurrent catalogue writers until commit;
    lock='update' is taken by catalogue writers (admin)."""
    suffix = {None: "", "share": " FOR SHARE", "update": " FOR UPDATE"}[lock]
    return int((await conn.execute(text(f"SELECT version FROM catalogue_state WHERE id = 1{suffix}"))).scalar_one())


async def city_centroid(conn: AsyncConnection, city: str) -> tuple[float, float]:
    row = (await conn.execute(text("SELECT avg(lat) AS lat, avg(lng) AS lng, count(*) AS n FROM restaurants WHERE city = :c"),
                              {"c": city})).mappings().one()
    if not row["n"]:
        raise ValueError(f"no restaurants seeded for {city}")
    return round(float(row["lat"]), 5), round(float(row["lng"]), 5)
