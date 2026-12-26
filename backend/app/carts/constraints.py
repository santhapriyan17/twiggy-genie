"""Tighten-only merging of cart constraints. A request can narrow constraints; it can never widen them."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.domain import allergens as allergen_dict
from app.domain import diets
from app.domain.errors import DomainError
from app.domain.models import CartConstraints, Profile


@dataclass
class ConstraintRequest:
    order_max_total_inr: int | None = None
    max_item_price_inr: int | None = None
    max_eta_minutes: int | None = None
    extra_allergens: list[str] = field(default_factory=list)
    diet: str | None = None


def _min(a: int | None, b: int | None) -> int | None:
    vals = [v for v in (a, b) if v is not None]
    return min(vals) if vals else None


def resolve_extra_allergens(terms: list[str]) -> frozenset[str]:
    """Resolve allergen terms from a tool argument. Unknown terms are rejected, never stored."""
    resolved = allergen_dict.resolve(terms)
    if resolved.untracked:
        raise DomainError("ALLERGEN_UNVERIFIABLE",
                          "These allergens are not recorded in the menu data, so dishes cannot be checked for them.",
                          {"terms": resolved.untracked})
    return frozenset(resolved.canonical)


def tighten(profile: Profile, current: CartConstraints, req: ConstraintRequest) -> tuple[CartConstraints, list[str]]:
    """Return (new constraints, warnings)."""
    warnings: list[str] = []
    for name in ("order_max_total_inr", "max_item_price_inr", "max_eta_minutes"):
        value = getattr(req, name)
        if value is not None and value <= 0:
            raise DomainError("INVALID_REQUEST", f"{name} must be positive", {"field": name})
    extra = current.extra_allergens | resolve_extra_allergens(req.extra_allergens)
    override, broadened = diets.tighten(profile.diet, current.diet_override, req.diet)
    if broadened:
        warnings.append(f"DIET_OVERRIDE_IGNORED: a '{req.diet}' request cannot widen the current diet rules")
    new = CartConstraints(
        order_max_total_inr=_min(current.order_max_total_inr, req.order_max_total_inr),
        max_item_price_inr=_min(current.max_item_price_inr, req.max_item_price_inr),
        max_eta_minutes=_min(current.max_eta_minutes, req.max_eta_minutes),
        extra_allergens=frozenset(extra),
        diet_override=override,
    )
    return new, warnings
