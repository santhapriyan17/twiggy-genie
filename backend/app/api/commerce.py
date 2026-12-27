"""Commerce REST API: eval token, auth, profile, catalogue, cart and orders."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.api.deps import current_user, rate_limit
from app.auth import service as auth
from app.carts import service as carts
from app.carts.constraints import ConstraintRequest
from app.config import get_settings
from app.domain.errors import DomainError
from app.domain.normalize import normalize_city, normalize_diet
from app.orders import lifecycle, placement
from app.search import service as search

router = APIRouter(prefix="/api")
SURFACE = "rest"
Diet = Literal["veg", "jain", "eggetarian", "nonveg"]


class EvalTokenRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    diet: Diet
    allergens: list[Annotated[str, Field(max_length=60)]] = Field(default_factory=list, max_length=20)
    city: str
    budget: Annotated[int, Field(gt=0)] | None = None

    @field_validator("diet", mode="before")
    @classmethod
    def _norm_diet(cls, v: Any) -> Any:
        return normalize_diet(v)

    @field_validator("city", mode="before")
    @classmethod
    def _norm_city(cls, v: Any) -> Any:
        return normalize_city(v)


class TokenResponse(BaseModel):
    token: str


@router.post("/eval/token", response_model=TokenResponse)
async def eval_token(body: EvalTokenRequest, request: Request) -> TokenResponse:
    rate_limit(request, "eval_token", get_settings().rate_limit_eval_token_per_min)
    return TokenResponse(token=await auth.create_eval_user(body.diet, body.allergens, body.city, body.budget))


class SignupRequest(BaseModel):
    email: Annotated[str, Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")]
    password: Annotated[str, Field(min_length=8, max_length=128)]
    diet: Diet
    allergens: list[Annotated[str, Field(max_length=60)]] = Field(default_factory=list, max_length=20)
    city: str
    budget: Annotated[int, Field(gt=0)] | None = None

    @field_validator("diet", mode="before")
    @classmethod
    def _norm_diet(cls, v: Any) -> Any:
        return normalize_diet(v)

    @field_validator("city", mode="before")
    @classmethod
    def _norm_city(cls, v: Any) -> Any:
        return normalize_city(v)
    address_line: Annotated[str, Field(max_length=200)] | None = None
    delivery_lat: Annotated[float, Field(ge=-90, le=90)] | None = None
    delivery_lng: Annotated[float, Field(ge=-180, le=180)] | None = None


class LoginRequest(BaseModel):
    email: str
    password: str


@router.post("/auth/signup", response_model=TokenResponse)
async def signup(body: SignupRequest) -> TokenResponse:
    return TokenResponse(token=await auth.signup(body.email, body.password, body.diet, body.allergens, body.city,
                                                 body.budget, body.address_line, body.delivery_lat, body.delivery_lng))


@router.post("/auth/login", response_model=TokenResponse)
async def login(body: LoginRequest, request: Request) -> TokenResponse:
    rate_limit(request, "login", get_settings().rate_limit_login_per_min)
    return TokenResponse(token=await auth.login(body.email, body.password))


class ProfilePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    diet: Diet | None = None
    allergens: list[Annotated[str, Field(max_length=60)]] | None = Field(default=None, max_length=20)
    budget_inr: Annotated[int, Field(gt=0)] | None = None
    clear_budget: bool = False
    address_line: Annotated[str, Field(max_length=200)] | None = None
    delivery_lat: Annotated[float, Field(ge=-90, le=90)] | None = None
    delivery_lng: Annotated[float, Field(ge=-180, le=180)] | None = None
    confirm: bool = Field(default=False, description="Must be true: profile changes come from an explicit user action.")


@router.get("/me/profile")
async def get_profile(user_id: str = Depends(current_user)) -> dict[str, Any]:
    return await auth.get_profile(user_id)


@router.patch("/me/profile")
async def patch_profile(body: ProfilePatch, user_id: str = Depends(current_user)) -> dict[str, Any]:
    if not body.confirm:
        raise DomainError("INVALID_REQUEST", "Profile changes require confirm=true from an explicit user action.")
    changes = body.model_dump(exclude_none=True, exclude={"confirm", "clear_budget"})
    if body.clear_budget:
        changes["budget_inr"] = None
    return await auth.update_profile(user_id, changes)


@router.get("/restaurants")
async def list_restaurants(
    user_id: str = Depends(current_user),
    query: Annotated[str | None, Query(max_length=100)] = None,
    restaurant_name: Annotated[str | None, Query(max_length=80)] = None,
    cuisine: str | None = None,
    veg_only: bool = False,
    max_item_price_inr: Annotated[int | None, Query(ge=1)] = None,
    min_rating: Annotated[float | None, Query(ge=0, le=5)] = None,
    max_eta_minutes: Annotated[int | None, Query(ge=1, le=180)] = None,
    spice: str | None = None,
    diet: Diet | None = None,
    limit: Annotated[int, Query(ge=1, le=20)] = 10,
) -> dict[str, Any]:
    return await search.search_restaurants(user_id, search.SearchArgs(
        query=query, restaurant_name=restaurant_name, cuisine=cuisine, veg_only=veg_only,
        max_item_price_inr=max_item_price_inr, min_rating=min_rating, max_eta_minutes=max_eta_minutes, spice=spice,
        diet=diet, limit=limit))


@router.get("/restaurants/{restaurant_id}/menu")
async def menu(restaurant_id: str, user_id: str = Depends(current_user)) -> dict[str, Any]:
    return await search.get_menu(user_id, restaurant_id)


class ConstraintBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    extra_allergens: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=10)
    diet: Diet | None = None
    max_item_price_inr: Annotated[int, Field(ge=1)] | None = None
    order_max_total_inr: Annotated[int, Field(ge=1)] | None = None
    max_eta_minutes: Annotated[int, Field(ge=1, le=180)] | None = None

    def request(self) -> ConstraintRequest:
        return ConstraintRequest(order_max_total_inr=self.order_max_total_inr, max_item_price_inr=self.max_item_price_inr,
                                 max_eta_minutes=self.max_eta_minutes, extra_allergens=self.extra_allergens, diet=self.diet)


class CartItemBody(ConstraintBody):
    dish_id: Annotated[str, Field(pattern=r"^D[0-9]{4}$")]
    quantity: Annotated[int, Field(ge=0, le=50)] = 1
    mode: Literal["add", "set"] = "add"
    replace_cart: bool = False


@router.get("/cart")
async def get_cart(user_id: str = Depends(current_user)) -> dict[str, Any]:
    return await carts.view_cart(user_id)


@router.post("/cart/items")
async def cart_items(body: CartItemBody, user_id: str = Depends(current_user)) -> dict[str, Any]:
    return await carts.mutate(user_id, body.dish_id, body.quantity, body.mode, body.replace_cart, body.request(), SURFACE)


@router.delete("/cart")
async def clear_cart(user_id: str = Depends(current_user)) -> dict[str, Any]:
    return await carts.clear_cart(user_id, SURFACE)


@router.post("/orders/preview")
async def preview(body: ConstraintBody | None = None, user_id: str = Depends(current_user)) -> dict[str, Any]:
    return await placement.preview_order(user_id, (body or ConstraintBody()).request(), SURFACE)


class PlaceBody(BaseModel):
    confirmation_id: Annotated[str, Field(max_length=80)]


@router.post("/orders")
async def place(body: PlaceBody, user_id: str = Depends(current_user)) -> dict[str, Any]:
    return await placement.place_order(user_id, body.confirmation_id, SURFACE)


@router.get("/orders")
async def orders(user_id: str = Depends(current_user)) -> list[dict[str, Any]]:
    return await lifecycle.list_orders(user_id)


@router.get("/orders/{order_id}")
async def track(order_id: str, user_id: str = Depends(current_user)) -> dict[str, Any]:
    return await lifecycle.track_order(user_id, order_id)


@router.get("/orders/{order_id}/events")
async def track_live(order_id: str, user_id: str = Depends(current_user)) -> StreamingResponse:
    """G3: live tracking as Server-Sent Events. One `status` event now and one per change, until DELIVERED or
    CANCELLED. Ownership is checked before streaming (404 for anyone else's order)."""
    first = await lifecycle.track_order(user_id, order_id)

    async def stream() -> AsyncIterator[bytes]:
        async for event in lifecycle.status_events(user_id, order_id, first):
            yield f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n".encode()

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class CancelBody(BaseModel):
    reason: Annotated[str, Field(max_length=200)] | None = None


@router.post("/orders/{order_id}/cancel")
async def cancel(order_id: str, body: CancelBody | None = None, user_id: str = Depends(current_user)) -> dict[str, Any]:
    return await lifecycle.cancel_order(user_id, order_id, body.reason if body else None, SURFACE)
