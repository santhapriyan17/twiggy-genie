"""Typed output schemas for the eight MCP tools.

Every tool returns the same envelope shape, for success and for business failure:
  { "ok": true,  "data": <tool data>, "error": null }                 isError = false
  { "ok": false, "data": null,        "error": {code, message, details} } isError = true
The declared outputSchema is exactly this envelope, so structuredContent always validates.
Service results are validated against these models before they are returned (extra keys forbidden).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ErrorInfo(Strict):
    code: str
    message: str
    details: dict[str, Any] = {}


class ViolationOut(Strict):
    code: str
    message: str
    details: dict[str, Any] = {}


class DishSummary(Strict):
    dish_id: str
    name: str
    base_name: str
    variant: str | None
    price_inr: int
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    allergen_status: Literal["LISTED_ALLERGENS", "NO_LISTED_ALLERGENS", "UNVERIFIED"]
    prep_minutes: int
    rating: float
    eta_minutes: int


class RestaurantResult(Strict):
    restaurant_id: str
    name: str
    cuisine: str
    rating: float
    is_open: bool
    open_hours: str
    description: str
    match_type: Literal["name_exact", "dish_or_cuisine", "all"]
    eta_minutes_min: int
    eta_minutes_max: int
    safe_dish_count: int
    top_dishes: list[DishSummary]


class NameSuggestion(Strict):
    restaurant_id: str
    name: str
    similarity: float


class UnsafeMatch(Strict):
    dish_id: str
    name: str
    restaurant_id: str
    reasons: list[ViolationOut]


class SearchData(Strict):
    city: str
    applied_constraints: dict[str, Any]
    ordering_blocked: bool
    blocked_reasons: list[str]
    results: list[RestaurantResult]
    name_suggestions: list[NameSuggestion]
    matched_unsafe: list[UnsafeMatch]
    excluded_summary: dict[str, int]
    warnings: list[str]


class MenuDish(DishSummary):
    orderable: bool
    blocked_reasons: list[ViolationOut]


class MenuRestaurant(Strict):
    restaurant_id: str
    name: str
    cuisine: str
    city: str
    rating: float
    is_open: bool
    open_hours: str
    description: str


class MenuData(Strict):
    restaurant: MenuRestaurant
    dishes: list[MenuDish]
    ordering_blocked: bool


class CartRestaurant(Strict):
    restaurant_id: str
    name: str


class CartLineOut(Strict):
    dish_id: str
    name: str
    unit_price_inr: int
    quantity: int
    line_total_inr: int
    allergens: list[str]
    allergen_status: str
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool


class LimitsOut(Strict):
    max_item_price_inr: int | None
    order_max_total_inr: int | None
    profile_budget_inr: int | None
    effective_order_cap_inr: int | None
    high_value_threshold_inr: int


class ConstraintsOut(Strict):
    order_max_total_inr: int | None
    max_item_price_inr: int | None
    max_eta_minutes: int | None
    extra_allergens: list[str]
    diet_override: str | None


class IssueOut(Strict):
    dish_id: str | None = None
    code: str
    message: str
    details: dict[str, Any] = {}


class CartData(Strict):
    restaurant: CartRestaurant | None
    lines: list[CartLineOut]
    total_inr: int
    eta_minutes: int | None
    cart_version: int
    constraints: ConstraintsOut
    limits: LimitsOut
    requires_reconfirmation: bool
    issues: list[IssueOut]


class CartChange(Strict):
    dish_id: str
    previous_quantity: int
    new_quantity: int


class AddToCartData(CartData):
    change: CartChange
    warnings: list[str]


class PreviewLine(Strict):
    dish_id: str
    name: str
    unit_price_inr: int
    quantity: int
    line_total_inr: int
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool


class PreviewDelivery(Strict):
    address_line: str
    approximate: bool


class PreviewData(Strict):
    confirmation_id: str
    expires_at: str
    restaurant: CartRestaurant
    lines: list[PreviewLine]
    total_inr: int
    eta_minutes: int | None
    delivery: PreviewDelivery
    limits: LimitsOut
    requires_reconfirmation: bool
    warnings: list[str]
    instructions: str


class PlaceData(Strict):
    status: Literal["PLACED", "RECONFIRMATION_REQUIRED"]
    order_id: str | None
    total_inr: int
    eta_minutes: int | None
    placed_at: str | None
    reconfirmation_id: str | None
    expires_at: str | None
    message: str
    idempotent_replay: bool


class TimelineEntry(Strict):
    status: str
    at: str


class TrackDelivery(Strict):
    address_line: str
    source: str


class OrderItemOut(Strict):
    dish_id: str
    name: str
    unit_price_inr: int
    quantity: int
    line_total_inr: int


class TrackData(Strict):
    order_id: str
    status: Literal["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]
    timeline: list[TimelineEntry]
    restaurant_id: str
    items: list[OrderItemOut]
    total_inr: int
    eta_minutes: int
    placed_at: str
    expected_delivery_at: str
    delivery: TrackDelivery
    cancellable: bool


class CancelData(Strict):
    order_id: str
    status: Literal["CANCELLED"]
    cancelled_at: str
    already_cancelled: bool


def _envelope(name: str, data_model: type[BaseModel]) -> type[BaseModel]:
    return type(name, (Strict,), {
        "__annotations__": {"ok": bool, "data": data_model | None, "error": ErrorInfo | None},
        "data": None, "error": None, "__module__": __name__,
    })


SearchResult = _envelope("SearchResult", SearchData)
MenuResult = _envelope("MenuResult", MenuData)
CartResult = _envelope("CartResult", CartData)
AddToCartResult = _envelope("AddToCartResult", AddToCartData)
PreviewResult = _envelope("PreviewResult", PreviewData)
PlaceResult = _envelope("PlaceResult", PlaceData)
TrackResult = _envelope("TrackResult", TrackData)
CancelResult = _envelope("CancelResult", CancelData)
