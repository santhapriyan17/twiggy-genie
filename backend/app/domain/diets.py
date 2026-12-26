"""Diet permissions as explicit allowed sets of dish diet classes. Tightening is set intersection."""

from __future__ import annotations

from typing import Literal

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
DIETS: tuple[Diet, ...] = ("nonveg", "eggetarian", "veg", "jain")

# Dish diet classes derived only from source fields veg_type and jain_friendly.
VEG_JAIN = "veg_jain"          # veg_type == veg and jain_friendly
VEG_NON_JAIN = "veg_non_jain"  # veg_type == veg and not jain_friendly
EGG = "egg"                    # veg_type == egg
NONVEG = "nonveg"              # veg_type == nonveg
ALL_CLASSES = frozenset({VEG_JAIN, VEG_NON_JAIN, EGG, NONVEG})

ALLOWED: dict[str, frozenset[str]] = {
    "nonveg": ALL_CLASSES,
    "eggetarian": frozenset({VEG_JAIN, VEG_NON_JAIN, EGG}),
    "veg": frozenset({VEG_JAIN, VEG_NON_JAIN}),
    "jain": frozenset({VEG_JAIN}),
}


def dish_class(veg_type: str, jain_friendly: bool) -> str:
    if veg_type == "veg":
        return VEG_JAIN if jain_friendly else VEG_NON_JAIN
    if veg_type == "egg":
        return EGG
    if veg_type == "nonveg":
        return NONVEG
    raise ValueError(f"unknown veg_type {veg_type!r}")


def allowed_classes(profile_diet: str, override: str | None) -> frozenset[str]:
    """Profile set intersected with the override set; an override can never add a class."""
    allowed = ALLOWED[profile_diet]
    if override:
        allowed = allowed & ALLOWED[override]
    return allowed


def diet_for_classes(classes: frozenset[str]) -> str:
    """Name of the diet whose allowed set equals `classes` (always exists because the sets are nested)."""
    for diet, allowed in ALLOWED.items():
        if allowed == classes:
            return diet
    raise ValueError(f"no diet has exactly {sorted(classes)}")


def tighten(profile_diet: str, current_override: str | None, requested: str | None) -> tuple[str | None, bool]:
    """Return (new_override, broadened_request_ignored).

    The stored override is the named diet equal to profile ∩ current ∩ requested. If the requested
    diet is broader than what is already allowed, the result is unchanged and the flag is True.
    """
    base = allowed_classes(profile_diet, current_override)
    if requested is None:
        return current_override, False
    requested_set = ALLOWED[requested]
    broadened = not (requested_set <= base)  # the part of the request that would widen access is ignored
    new = base & requested_set
    new_override = None if new == ALLOWED[profile_diet] else diet_for_classes(new)
    return new_override, broadened


def is_allowed(profile_diet: str, override: str | None, veg_type: str, jain_friendly: bool) -> bool:
    return dish_class(veg_type, jain_friendly) in allowed_classes(profile_diet, override)
