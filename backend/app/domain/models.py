"""Plain domain records passed between repositories, the policy engine and services."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Profile:
    user_id: str
    version: int
    city: str
    diet: str
    allergens: frozenset[str]
    untracked_allergens: tuple[str, ...]
    alias_version: str
    budget_inr: int | None
    address_line: str
    delivery_lat: float
    delivery_lng: float
    delivery_point_source: str


@dataclass(frozen=True)
class CartConstraints:
    order_max_total_inr: int | None = None
    max_item_price_inr: int | None = None
    max_eta_minutes: int | None = None
    extra_allergens: frozenset[str] = field(default_factory=frozenset)
    diet_override: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "order_max_total_inr": self.order_max_total_inr,
            "max_item_price_inr": self.max_item_price_inr,
            "max_eta_minutes": self.max_eta_minutes,
            "extra_allergens": sorted(self.extra_allergens),
            "diet_override": self.diet_override,
        }


@dataclass(frozen=True)
class Restaurant:
    id: str
    name: str
    city: str
    cuisine: str
    safe_description: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    price_band: int


@dataclass(frozen=True)
class Dish:
    id: str
    restaurant: Restaurant
    name: str
    base_name: str
    variant: str | None
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: tuple[str, ...]
    allergen_status: str
    price_inr: int
    prep_minutes: int
    rating: float


@dataclass(frozen=True)
class CartLine:
    dish: Dish
    quantity: int

    @property
    def line_total_inr(self) -> int:
        return self.dish.price_inr * self.quantity
