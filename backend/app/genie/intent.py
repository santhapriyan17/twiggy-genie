"""Structured intent: the ONLY thing the LLM produces. Every field is validated; nothing here authorises anything."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_QUANTITY = 50  # most of one dish in a single order; larger counts are answered deterministically by Genie

Action = Literal["order", "set_quantity", "swap", "remove", "restrict", "cancel_order", "track_order", "show_cart",
                 "change_restaurant", "help", "unknown"]


class Intent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Action = "unknown"
    dish_words: Annotated[str, Field(max_length=80)] | None = Field(
        default=None, description="Food words the user asked for, e.g. 'chicken biryani'. No restaurant names.")
    cuisine: Literal["South Indian", "Chinese", "Street Food", "Healthy", "North Indian", "Seafood", "Biryani",
                     "Desserts"] | None = None
    restaurant_name: Annotated[str, Field(max_length=80)] | None = None
    spice: Literal["mild", "medium", "spicy", "very_spicy"] | None = None
    spice_relative: Literal["less", "more"] | None = None
    quantity: Annotated[int, Field(ge=1, le=MAX_QUANTITY)] | None = None
    group_without_number: bool = Field(default=False, description="True for phrases like 'for the office' with no number.")
    order_max_total_inr: Annotated[int, Field(ge=1, le=100000)] | None = None
    max_eta_minutes: Annotated[int, Field(ge=1, le=180)] | None = None
    allergens: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=10)
    diet: Literal["veg", "jain", "eggetarian", "nonveg"] | None = None
    loosen_request: bool = Field(default=False, description="True if the user asks to relax an allergy or diet rule.")
    referent: Annotated[str, Field(max_length=60)] | None = Field(
        default=None, description="Cart item the user refers to in swap/remove/set_quantity, e.g. 'paneer'.")
    meal_word: bool = Field(default=False, description="True if the message names a meal: lunch, dinner, breakfast, food.")
    append: bool = Field(default=False, description="True if the user wants this added to the existing cart "
                                                    "('add a dessert', 'also a lassi'), not a new order.")
    replace: bool = Field(default=False, description="True if the user explicitly wants this instead of the current "
                                                     "cart ('instead', 'rather').")
