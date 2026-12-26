"""The eight MCP tools. Handlers are thin: identity from context, one service call, one envelope."""

import json
import logging
from collections.abc import Awaitable
from typing import Annotated, Any, Literal

import mcp.types as t
from mcp.server import MCPServer
from pydantic import BaseModel, Field

from app.auth.context import current_user_id
from app.carts import service as carts
from app.carts.constraints import ConstraintRequest
from app.domain.errors import DomainError
from app.mcp import schemas as s
from app.orders import lifecycle, placement
from app.orders.confirmations import CONFIRMATION_PATTERN
from app.search import service as search

log = logging.getLogger("twiggy.mcp")

SURFACE = "mcp"
Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
Cuisine = Literal["South Indian", "Chinese", "Street Food", "Healthy", "North Indian", "Seafood", "Biryani", "Desserts"]
AllergenList = Annotated[list[Annotated[str, Field(max_length=40)]] | None,
                         Field(max_length=10, description="Extra allergens for this cart (tighten-only).")]
PositiveInr = Annotated[int | None, Field(ge=1, le=100000)]
EtaMinutes = Annotated[int | None, Field(ge=1, le=180)]


async def _envelope(envelope: type[BaseModel], data_model: type[BaseModel], work: Awaitable[dict[str, Any]]) -> t.CallToolResult:
    try:
        data = data_model.model_validate(await work)
        env = envelope(ok=True, data=data, error=None)
        is_error = False
    except DomainError as e:
        env = envelope(ok=False, data=None, error=s.ErrorInfo(**e.to_dict()))
        is_error = True
    except Exception:  # never leak internals; log for operators
        log.exception("tool failure")
        env = envelope(ok=False, data=None, error=s.ErrorInfo(code="INTERNAL_ERROR", message="Internal error.", details={}))
        is_error = True
    payload = env.model_dump(mode="json")
    return t.CallToolResult(content=[t.TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))],
                            structuredContent=payload, isError=is_error)


def _uid() -> str:
    uid = current_user_id.get()
    if uid is None:
        raise DomainError("UNAUTHORIZED", "Missing authenticated user.")
    return uid


def register_tools(server: MCPServer) -> None:
    read_only = t.ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

    @server.tool(annotations=read_only)
    async def search_restaurants(
        query: Annotated[str | None, Field(max_length=100, description="Dish or cuisine words. Never matched against restaurant names.")] = None,
        restaurant_name: Annotated[str | None, Field(max_length=80, description="Restaurant name lookup in the user's city.")] = None,
        cuisine: Cuisine | None = None,
        veg_only: bool = False,
        max_item_price_inr: PositiveInr = None,
        min_rating: Annotated[float | None, Field(ge=0, le=5)] = None,
        max_eta_minutes: EtaMinutes = None,
        spice: Literal["mild", "medium", "spicy", "very_spicy"] | None = None,
        extra_allergens: AllergenList = None,
        diet: Diet | None = None,
        limit: Annotated[int, Field(ge=1, le=20)] = 10,
    ) -> Annotated[t.CallToolResult, s.SearchResult]:
        """Find open restaurants in the user's city with dishes that pass every diet, allergen, price and ETA rule.
        Profile rules and persisted cart constraints always apply; arguments can only narrow them."""
        async def work() -> dict[str, Any]:
            return await search.search_restaurants(_uid(), search.SearchArgs(
                query=query, restaurant_name=restaurant_name, cuisine=cuisine, veg_only=veg_only,
                max_item_price_inr=max_item_price_inr, min_rating=min_rating, max_eta_minutes=max_eta_minutes,
                spice=spice, extra_allergens=extra_allergens or [], diet=diet, limit=limit))
        return await _envelope(s.SearchResult, s.SearchData, work())

    @server.tool(annotations=read_only)
    async def get_menu(
        restaurant_id: Annotated[str, Field(pattern=r"^R[0-9]{3}$")],
    ) -> Annotated[t.CallToolResult, s.MenuResult]:
        """List all dishes of a restaurant with per-dish 'orderable' flags and the reasons a dish is blocked."""
        async def work() -> dict[str, Any]:
            return await search.get_menu(_uid(), restaurant_id)
        return await _envelope(s.MenuResult, s.MenuData, work())

    @server.tool(annotations=t.ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False,
                                               openWorldHint=False))
    async def add_to_cart(
        dish_id: Annotated[str, Field(pattern=r"^D[0-9]{4}$")],
        quantity: Annotated[int, Field(ge=0, le=50, description="mode=add: 1-50. mode=set: 0-50, 0 removes the line.")] = 1,
        mode: Literal["add", "set"] = "add",
        replace_cart: bool = False,
        extra_allergens: AllergenList = None,
        diet: Diet | None = None,
        max_item_price_inr: PositiveInr = None,
        order_max_total_inr: PositiveInr = None,
        max_eta_minutes: EtaMinutes = None,
    ) -> Annotated[t.CallToolResult, s.AddToCartResult]:
        """Add, change or remove a cart line. Constraint arguments are tighten-only, persist on the cart, and the
        whole resulting cart is validated."""
        async def work() -> dict[str, Any]:
            return await carts.mutate(_uid(), dish_id, quantity, mode, replace_cart, ConstraintRequest(
                order_max_total_inr=order_max_total_inr, max_item_price_inr=max_item_price_inr,
                max_eta_minutes=max_eta_minutes, extra_allergens=extra_allergens or [], diet=diet), SURFACE)
        return await _envelope(s.AddToCartResult, s.AddToCartData, work())

    @server.tool(annotations=read_only)
    async def view_cart() -> Annotated[t.CallToolResult, s.CartResult]:
        """Show the cart, its total, ETA, persisted constraints, money limits and any current issues."""
        async def work() -> dict[str, Any]:
            return await carts.view_cart(_uid())
        return await _envelope(s.CartResult, s.CartData, work())

    @server.tool(annotations=t.ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False,
                                               openWorldHint=False))
    async def preview_order(
        order_max_total_inr: PositiveInr = None,
        max_item_price_inr: PositiveInr = None,
        max_eta_minutes: EtaMinutes = None,
        extra_allergens: AllergenList = None,
        diet: Diet | None = None,
    ) -> Annotated[t.CallToolResult, s.PreviewResult]:
        """Validate the whole cart and return a single-use confirmation_id bound to this exact cart, profile and menu.
        Show the preview to the user; any later change invalidates the confirmation."""
        async def work() -> dict[str, Any]:
            return await placement.preview_order(_uid(), ConstraintRequest(
                order_max_total_inr=order_max_total_inr, max_item_price_inr=max_item_price_inr,
                max_eta_minutes=max_eta_minutes, extra_allergens=extra_allergens or [], diet=diet), SURFACE)
        return await _envelope(s.PreviewResult, s.PreviewData, work())

    @server.tool(annotations=t.ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True,
                                               openWorldHint=False))
    async def place_order(
        confirmation_id: Annotated[str, Field(pattern=CONFIRMATION_PATTERN,
                                              description="confirmation_id from preview_order, or reconfirmation_id.")],
    ) -> Annotated[t.CallToolResult, s.PlaceResult]:
        """Place the previewed order. Requires a valid, unexpired confirmation_id from preview_order. Orders above the
        high-value threshold return RECONFIRMATION_REQUIRED first. Retries never create a second order."""
        async def work() -> dict[str, Any]:
            return await placement.place_order(_uid(), confirmation_id, SURFACE)
        return await _envelope(s.PlaceResult, s.PlaceData, work())

    @server.tool(annotations=read_only)
    async def track_order(
        order_id: Annotated[str, Field(min_length=1, max_length=64)],
    ) -> Annotated[t.CallToolResult, s.TrackResult]:
        """Current status and timeline of one of the user's orders."""
        async def work() -> dict[str, Any]:
            return await lifecycle.track_order(_uid(), order_id)
        return await _envelope(s.TrackResult, s.TrackData, work())

    @server.tool(annotations=t.ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True,
                                               openWorldHint=False))
    async def cancel_order(
        order_id: Annotated[str, Field(min_length=1, max_length=64)],
        reason: Annotated[str | None, Field(max_length=200)] = None,
    ) -> Annotated[t.CallToolResult, s.CancelResult]:
        """Cancel an order while it is PLACED or ACCEPTED."""
        async def work() -> dict[str, Any]:
            return await lifecycle.cancel_order(_uid(), order_id, reason, SURFACE)
        return await _envelope(s.CancelResult, s.CancelData, work())


TOOL_NAMES = ("search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order",
              "track_order", "cancel_order")
