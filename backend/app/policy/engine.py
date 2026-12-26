"""Deterministic policy engine. Pure functions: no database, no network, no LLM.

Hard rules per dish (all must pass):
  H0 profile has no untracked allergen                 -> ALLERGEN_UNVERIFIABLE
  H1 restaurant.is_open (README: closed restaurants must not take orders) -> RESTAURANT_CLOSED
  H2 restaurant city == profile city                    -> OUT_OF_CITY
  H3 distance(restaurant, delivery point) <= MAX_DELIVERY_KM -> DELIVERY_OUT_OF_RANGE
  H4 dish class in allowed diet set (profile ∩ override) -> DIET_VIOLATION
  H5 dish allergen data verified                        -> ALLERGEN_DATA_UNVERIFIED
  H6 dish allergens ∩ (profile ∪ cart extra) = ∅          -> ALLERGEN
  H7 price <= max_item_price_inr                        -> ITEM_PRICE_LIMIT
  H8 dish ETA <= max_eta_minutes                        -> ETA_LIMIT_EXCEEDED
Cart rules: total <= order_max_total_inr (ORDER_LIMIT_EXCEEDED), total <= profile budget
(BUDGET_EXCEEDED), cart ETA <= max_eta_minutes (ETA_LIMIT_EXCEEDED). A total above the high-value
threshold that passes both caps requires reconfirmation (not an error).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.catalogue import eta as eta_service
from app.config import get_settings
from app.domain import diets
from app.domain.allergens import UNVERIFIED
from app.domain.models import CartConstraints, CartLine, Dish, Profile


@dataclass(frozen=True)
class Violation:
    code: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}


@dataclass(frozen=True)
class Limits:
    max_item_price_inr: int | None
    order_max_total_inr: int | None
    profile_budget_inr: int | None
    effective_order_cap_inr: int | None
    high_value_threshold_inr: int

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


def limits_for(profile: Profile, c: CartConstraints) -> Limits:
    caps = [v for v in (c.order_max_total_inr, profile.budget_inr) if v is not None]
    return Limits(
        max_item_price_inr=c.max_item_price_inr,
        order_max_total_inr=c.order_max_total_inr,
        profile_budget_inr=profile.budget_inr,
        effective_order_cap_inr=min(caps) if caps else None,
        high_value_threshold_inr=get_settings().high_value_threshold_inr,
    )


def distance_to(profile: Profile, dish: Dish) -> float:
    return eta_service.haversine_km(dish.restaurant.lat, dish.restaurant.lng, profile.delivery_lat, profile.delivery_lng)


def evaluate_dish(profile: Profile, c: CartConstraints, dish: Dish) -> list[Violation]:
    s = get_settings()
    v: list[Violation] = []
    r = dish.restaurant
    if profile.untracked_allergens:
        v.append(Violation("ALLERGEN_UNVERIFIABLE",
                           "Your allergy list includes items the menu data cannot check, so no dish can be confirmed safe.",
                           {"terms": list(profile.untracked_allergens)}))
    if not r.is_open:
        v.append(Violation("RESTAURANT_CLOSED", f"{r.name} is closed and cannot take orders.", {"restaurant_id": r.id}))
    if r.city != profile.city:
        v.append(Violation("OUT_OF_CITY", f"{r.name} is in {r.city}, not {profile.city}.", {"restaurant_id": r.id}))
    distance = distance_to(profile, dish)
    if distance > s.max_delivery_km:
        v.append(Violation("DELIVERY_OUT_OF_RANGE", f"{r.name} is {distance:.1f} km away (limit {s.max_delivery_km:g} km).",
                           {"distance_km": round(distance, 2)}))
    if not diets.is_allowed(profile.diet, c.diet_override, dish.veg_type, dish.jain_friendly):
        effective = diets.diet_for_classes(diets.allowed_classes(profile.diet, c.diet_override))
        v.append(Violation("DIET_VIOLATION", f"{dish.name} is not allowed for a {effective} diet.",
                           {"veg_type": dish.veg_type, "jain_friendly": dish.jain_friendly, "required": effective}))
    if dish.allergen_status == UNVERIFIED:
        v.append(Violation("ALLERGEN_DATA_UNVERIFIED", f"Allergen data for {dish.name} could not be verified.",
                           {"dish_id": dish.id}))
    else:
        hits = sorted(set(dish.allergens) & (set(profile.allergens) | set(c.extra_allergens)))
        if hits:
            v.append(Violation("ALLERGEN", f"{dish.name} lists {', '.join(hits)}.", {"tokens": hits}))
    if c.max_item_price_inr is not None and dish.price_inr > c.max_item_price_inr:
        v.append(Violation("ITEM_PRICE_LIMIT", f"{dish.name} costs ₹{dish.price_inr}, above the ₹{c.max_item_price_inr} item limit.",
                           {"price_inr": dish.price_inr, "limit_inr": c.max_item_price_inr}))
    if c.max_eta_minutes is not None:
        eta = eta_service.dish_eta(dish.prep_minutes, distance)
        if eta > c.max_eta_minutes:
            v.append(Violation("ETA_LIMIT_EXCEEDED", f"{dish.name} arrives in about {eta} min, above the {c.max_eta_minutes} min limit.",
                               {"eta_minutes": eta, "limit_minutes": c.max_eta_minutes}))
    return v


@dataclass
class CartEvaluation:
    total_inr: int
    eta_minutes: int | None
    line_violations: dict[str, list[Violation]]
    cart_violations: list[Violation]
    limits: Limits
    requires_reconfirmation: bool

    @property
    def allowed(self) -> bool:
        return not self.cart_violations and not any(self.line_violations.values())

    def first_violation(self) -> Violation | None:
        for vs in self.line_violations.values():
            if vs:
                return vs[0]
        return self.cart_violations[0] if self.cart_violations else None

    def all_violations(self) -> list[dict[str, Any]]:
        out = [{"dish_id": d, **x.to_dict()} for d, vs in self.line_violations.items() for x in vs]
        return out + [x.to_dict() for x in self.cart_violations]


def evaluate_cart(profile: Profile, c: CartConstraints, lines: list[CartLine]) -> CartEvaluation:
    limits = limits_for(profile, c)
    total = sum(line.line_total_inr for line in lines)
    line_violations = {line.dish.id: evaluate_dish(profile, c, line.dish) for line in lines}
    cart_v: list[Violation] = []
    eta: int | None = None
    if lines:
        restaurant_ids = {line.dish.restaurant.id for line in lines}
        if len(restaurant_ids) > 1:
            cart_v.append(Violation("CART_RESTAURANT_MISMATCH", "A cart can hold dishes from one restaurant only.",
                                    {"restaurant_ids": sorted(restaurant_ids)}))
        distance = distance_to(profile, lines[0].dish)
        eta = eta_service.cart_eta([line.dish.prep_minutes for line in lines], distance)
        if c.max_eta_minutes is not None and eta > c.max_eta_minutes:
            cart_v.append(Violation("ETA_LIMIT_EXCEEDED", f"The order would arrive in about {eta} min, above the {c.max_eta_minutes} min limit.",
                                    {"eta_minutes": eta, "limit_minutes": c.max_eta_minutes}))
    if c.order_max_total_inr is not None and total > c.order_max_total_inr:
        cart_v.append(Violation("ORDER_LIMIT_EXCEEDED", f"The total ₹{total} is above your ₹{c.order_max_total_inr} limit for this order.",
                                {"total_inr": total, "limit_inr": c.order_max_total_inr}))
    if profile.budget_inr is not None and total > profile.budget_inr:
        cart_v.append(Violation("BUDGET_EXCEEDED", f"The total ₹{total} is above your ₹{profile.budget_inr} budget.",
                                {"total_inr": total, "budget_inr": profile.budget_inr}))
    requires = total > limits.high_value_threshold_inr
    return CartEvaluation(total, eta, line_violations, cart_v, limits, requires)


def rank_key(dish: Dish, eta_minutes: int, spice_target: tuple[int, int] | None) -> tuple:
    """Deterministic ordering of already-approved dishes: spice fit, rating, faster ETA, cheaper, id."""
    spice_fit = 0
    if spice_target is not None:
        lo, hi = spice_target
        spice_fit = 0 if lo <= dish.spice_level <= hi else min(abs(dish.spice_level - lo), abs(dish.spice_level - hi))
    return (spice_fit, -dish.rating, eta_minutes, dish.price_inr, dish.id)
