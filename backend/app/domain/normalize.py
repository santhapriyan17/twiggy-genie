"""Lenient normalisation of city and diet names at the API boundary (exact canonical values are stored)."""

from __future__ import annotations

from typing import Any

from app.domain.vocab import CITIES

_CITY_ALIASES = {c.casefold(): c for c in CITIES} | {
    "bangalore": "Bengaluru", "bengalooru": "Bengaluru", "bombay": "Mumbai", "new delhi": "Delhi",
    "madras": "Chennai", "poona": "Pune",
}
_DIET_ALIASES = {
    "veg": "veg", "vegetarian": "veg", "jain": "jain", "eggetarian": "eggetarian", "eggitarian": "eggetarian",
    "ovo vegetarian": "eggetarian", "nonveg": "nonveg", "non veg": "nonveg", "non-veg": "nonveg", "non_veg": "nonveg",
    "non vegetarian": "nonveg", "non-vegetarian": "nonveg",
}


def normalize_city(value: Any) -> Any:
    if isinstance(value, str):
        return _CITY_ALIASES.get(" ".join(value.split()).casefold(), value)
    return value


def normalize_diet(value: Any) -> Any:
    if isinstance(value, str):
        return _DIET_ALIASES.get(" ".join(value.split()).casefold(), value)
    return value
