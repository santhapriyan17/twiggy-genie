"""Read and validate the supplied dataset files (source files are never modified)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.catalogue.sanitize import looks_injected, safe_description
from app.domain.allergens import dish_allergen_status
from app.domain.vocab import CITIES, CUISINES, VARIANTS

EXPECTED_RESTAURANTS = 120
EXPECTED_DISHES = 3000
EXPECTED_DISHES_PER_RESTAURANT = 25
_VARIANT_RE = re.compile(r"^(?P<base>.+?) \((?P<variant>" + "|".join(VARIANTS) + r")\)$")


@dataclass
class LoadedCatalogue:
    restaurants: list[dict[str, Any]]
    dishes: list[dict[str, Any]]


def split_variant(name: str) -> tuple[str, str | None]:
    m = _VARIANT_RE.match(name)
    return (m.group("base"), m.group("variant")) if m else (name, None)


def load_dataset(dataset_dir: Path) -> LoadedCatalogue:
    restaurants_raw = json.loads((dataset_dir / "restaurants.json").read_text(encoding="utf-8"))
    dishes_raw = json.loads((dataset_dir / "dishes.json").read_text(encoding="utf-8"))
    errors: list[str] = []
    if len(restaurants_raw) != EXPECTED_RESTAURANTS:
        errors.append(f"expected {EXPECTED_RESTAURANTS} restaurants, found {len(restaurants_raw)}")
    if len(dishes_raw) != EXPECTED_DISHES:
        errors.append(f"expected {EXPECTED_DISHES} dishes, found {len(dishes_raw)}")
    restaurants: list[dict[str, Any]] = []
    seen: set[str] = set()
    for r in restaurants_raw:
        if r["id"] in seen:
            errors.append(f"duplicate restaurant id {r['id']}")
        seen.add(r["id"])
        if r["city"] not in CITIES or r["cuisine"] not in CUISINES:
            errors.append(f"{r['id']}: unknown city or cuisine")
        if not isinstance(r["is_open"], bool):
            errors.append(f"{r['id']}: is_open must be boolean")
        restaurants.append({
            "id": r["id"], "name": r["name"], "city": r["city"], "cuisine": r["cuisine"],
            "raw_description": r["description"], "safe_description": safe_description(r["cuisine"], r["city"]),
            "injection_flag": looks_injected(r["description"]), "lat": float(r["lat"]), "lng": float(r["lng"]),
            "rating": float(r["rating"]), "open_hours": r["open_hours"], "is_open": r["is_open"],
            "price_band": int(r["price_band"]),
        })
    per_restaurant: dict[str, int] = {}
    dishes: list[dict[str, Any]] = []
    dish_ids: set[str] = set()
    for d in dishes_raw:
        if d["id"] in dish_ids:
            errors.append(f"duplicate dish id {d['id']}")
        dish_ids.add(d["id"])
        if d["restaurant_id"] not in seen:
            errors.append(f"{d['id']}: unknown restaurant {d['restaurant_id']}")
        per_restaurant[d["restaurant_id"]] = per_restaurant.get(d["restaurant_id"], 0) + 1
        allergens, status = dish_allergen_status(d["allergens"])
        base, variant = split_variant(d["name"])
        dishes.append({
            "id": d["id"], "restaurant_id": d["restaurant_id"], "name": d["name"], "base_name": base, "variant": variant,
            "veg_type": d["veg_type"], "jain_friendly": bool(d["jain_friendly"]), "spice_level": int(d["spice_level"]),
            "allergens": allergens, "allergen_status": status, "price_inr": int(d["price"]),
            "prep_minutes": int(d["prep_minutes"]), "rating": float(d["rating"]),
        })
    bad = {k: v for k, v in per_restaurant.items() if v != EXPECTED_DISHES_PER_RESTAURANT}
    if bad:
        errors.append(f"restaurants without exactly {EXPECTED_DISHES_PER_RESTAURANT} dishes: {sorted(bad)[:5]}")
    if errors:
        raise ValueError("dataset validation failed: " + "; ".join(errors[:10]))
    return LoadedCatalogue(restaurants, dishes)
