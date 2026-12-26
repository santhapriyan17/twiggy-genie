"""Operator endpoints for catalogue changes (guarded by ADMIN_TOKEN). Used by tests and demos."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.api.deps import require_admin
from app.catalogue import admin

router = APIRouter(prefix="/api/admin", dependencies=[Depends(require_admin)])


class RestaurantPatch(BaseModel):
    is_open: bool


class DishPatch(BaseModel):
    price_inr: Annotated[int, Field(gt=0, le=100000)]


@router.post("/restaurants/{restaurant_id}")
async def patch_restaurant(restaurant_id: str, body: RestaurantPatch) -> dict[str, Any]:
    return await admin.set_restaurant_open(restaurant_id, body.is_open)


@router.post("/dishes/{dish_id}")
async def patch_dish(dish_id: str, body: DishPatch) -> dict[str, Any]:
    return await admin.set_dish_price(dish_id, body.price_inr)
