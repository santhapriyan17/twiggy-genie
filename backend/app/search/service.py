"""Search and menu services.

`query` matches dish base names and cuisine words only; it never matches restaurant names.
`restaurant_name` looks up restaurant names in the user's city: an exact (folded) match selects the
restaurant; otherwise close names are returned only as suggestions (difflib ratio >= NAME_SUGGESTION_MIN).
Persisted cart constraints always apply; call arguments narrow them for this call only.
"""

from __future__ import annotations

import difflib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from app.auth.service import load_profile
from app.carts.constraints import ConstraintRequest, tighten
from app.carts.service import read_cart
from app.catalogue import eta as eta_service
from app.catalogue import repository as catalogue
from app.database import transaction
from app.domain.allergens import fold
from app.domain.errors import DomainError
from app.domain.models import Dish
from app.domain.vocab import CITIES, CUISINE_SYNONYMS, SPICE_LEVELS
from app.policy import engine as policy

NAME_SUGGESTION_MIN = 0.6
SPELLING_MIN = 0.8
MAX_NAME_SUGGESTIONS = 5
TOP_DISHES_PER_RESTAURANT = 3
MAX_MATCHED_UNSAFE = 5
STOPWORDS = frozenset({"a", "an", "the", "some", "something", "food", "foods", "dish", "dishes", "meal", "please",
                       "order", "me", "get", "want", "i", "for", "with", "and", "of", "to", "any"})


@dataclass
class SearchArgs:
    query: str | None = None
    restaurant_name: str | None = None
    cuisine: str | None = None
    veg_only: bool = False
    max_item_price_inr: int | None = None
    min_rating: float | None = None
    max_eta_minutes: int | None = None
    spice: str | None = None
    extra_allergens: list[str] = field(default_factory=list)
    diet: str | None = None
    city: str | None = None
    limit: int = 10


def query_terms(query: str | None) -> tuple[str | None, list[str]]:
    """Split a query into (cuisine or None, dish tokens). A query that is only a cuisine phrase is a cuisine."""
    if not query:
        return None, []
    tokens = [t for t in fold(query).replace(",", " ").split() if t not in STOPWORDS]
    phrase = " ".join(tokens)
    if phrase in CUISINE_SYNONYMS:
        return CUISINE_SYNONYMS[phrase], []
    return None, tokens


def correct_tokens(tokens: list[str], dishes: list[Dish]) -> dict[str, str]:
    """Spelling fallback, used only when a query matches no dish at all: map each unknown token to the closest
    word in this city's dish names (difflib ratio >= SPELLING_MIN). Unknown tokens with no close word are kept, so
    a misspelling never widens the search to unrelated dishes."""
    vocab = sorted({w for d in dishes for w in fold(d.base_name).split()})
    known = set(vocab)
    fixes = {}
    for t in tokens:
        singular = t[:-1] if t.endswith("s") and len(t) > 3 else t
        if t in known or singular in known or len(t) < 4:
            continue
        close = difflib.get_close_matches(t, vocab, n=1, cutoff=SPELLING_MIN)
        if close:
            fixes[t] = close[0]
    return fixes


def dish_matches(dish: Dish, tokens: list[str]) -> bool:
    words = fold(dish.base_name).split()
    for t in tokens:
        singular = t[:-1] if t.endswith("s") and len(t) > 3 else t
        if not any(w == t or w == singular for w in words):
            return False
    return True


def dish_public(dish: Dish, eta_minutes: int) -> dict[str, Any]:
    return {
        "dish_id": dish.id, "name": dish.name, "base_name": dish.base_name, "variant": dish.variant,
        "price_inr": dish.price_inr, "veg_type": dish.veg_type, "jain_friendly": dish.jain_friendly,
        "spice_level": dish.spice_level, "allergens": list(dish.allergens), "allergen_status": dish.allergen_status,
        "prep_minutes": dish.prep_minutes, "rating": dish.rating, "eta_minutes": eta_minutes,
    }


async def search_restaurants(user_id: str, args: SearchArgs) -> dict[str, Any]:
    if args.cuisine is not None and args.cuisine not in {c for c in CUISINE_SYNONYMS.values()}:
        raise DomainError("INVALID_REQUEST", "unknown cuisine", {"field": "cuisine"})
    if args.spice is not None and args.spice not in SPICE_LEVELS:
        raise DomainError("INVALID_REQUEST", "unknown spice level", {"field": "spice"})
    if args.city is not None and args.city not in CITIES:
        raise DomainError("INVALID_REQUEST", "unknown city", {"field": "city"})
    async with transaction() as conn:
        profile = await load_profile(conn, user_id)
        if args.city is not None and args.city != profile.city:
            raise DomainError("OUT_OF_CITY", f"Search is limited to your delivery city, {profile.city}.",
                              {"profile_city": profile.city})
        cart = await read_cart(conn, user_id)
        diet = "veg" if args.veg_only and args.diet is None else args.diet
        constraints, warnings = tighten(profile, cart.constraints, ConstraintRequest(
            max_item_price_inr=args.max_item_price_inr, max_eta_minutes=args.max_eta_minutes,
            extra_allergens=args.extra_allergens, diet=diet))
        if args.veg_only and args.diet is not None:
            constraints, w2 = tighten(profile, constraints, ConstraintRequest(diet="veg"))
            warnings += w2
        dishes = await catalogue.dishes_in_city(conn, profile.city)

    restaurants = {d.restaurant.id: d.restaurant for d in dishes}
    name_exact: str | None = None
    suggestions: list[dict[str, Any]] = []
    if args.restaurant_name:
        wanted = fold(args.restaurant_name)
        for r in restaurants.values():
            if fold(r.name) == wanted:
                name_exact = r.id
        if name_exact is None:
            scored = sorted(((difflib.SequenceMatcher(None, wanted, fold(r.name)).ratio(), r) for r in restaurants.values()),
                            key=lambda x: (-x[0], x[1].id))
            suggestions = [{"restaurant_id": r.id, "name": r.name, "similarity": round(s, 3)}
                           for s, r in scored if s >= NAME_SUGGESTION_MIN][:MAX_NAME_SUGGESTIONS]

    q_cuisine, tokens = query_terms(args.query)
    cuisine = args.cuisine or q_cuisine
    spice_range = SPICE_LEVELS.get(args.spice) if args.spice else None

    def collect(tokens: list[str]) -> list[Dish]:
        out: list[Dish] = []
        for d in dishes:
            if args.restaurant_name and d.restaurant.id != name_exact:
                continue
            if cuisine and d.restaurant.cuisine != cuisine:
                continue
            if tokens and not dish_matches(d, tokens):
                continue
            if spice_range and not (spice_range[0] <= d.spice_level <= spice_range[1]):
                continue
            if args.min_rating is not None and d.restaurant.rating < args.min_rating:
                continue
            out.append(d)
        return out

    relevant = collect(tokens)
    # Spelling fallback costs extra passes only when the query found nothing and no dish name has all its words.
    if tokens and not relevant and not any(dish_matches(d, tokens) for d in dishes):
        fixes = correct_tokens(tokens, dishes)
        if fixes:
            tokens = [fixes.get(t, t) for t in tokens]
            warnings.append("QUERY_SPELLING_CORRECTED: " + ", ".join(f"{a} -> {b}" for a, b in fixes.items()))
            relevant = collect(tokens)

    excluded: Counter[str] = Counter()
    unsafe: list[dict[str, Any]] = []
    safe_by_restaurant: dict[str, list[tuple[Dish, int]]] = defaultdict(list)
    for d in relevant:
        violations = policy.evaluate_dish(profile, constraints, d)
        distance = policy.distance_to(profile, d)
        eta = eta_service.dish_eta(d.prep_minutes, distance)
        if violations:
            for code in {v.code for v in violations}:
                excluded[code] += 1
            if len(unsafe) < MAX_MATCHED_UNSAFE and any(v.code in {"ALLERGEN", "DIET_VIOLATION"} for v in violations):
                unsafe.append({"dish_id": d.id, "name": d.name, "restaurant_id": d.restaurant.id,
                               "reasons": [v.to_dict() for v in violations]})
            continue
        safe_by_restaurant[d.restaurant.id].append((d, eta))

    results = []
    for rid, items in safe_by_restaurant.items():
        items.sort(key=lambda it: policy.rank_key(it[0], it[1], spice_range))
        r = restaurants[rid]
        etas = [e for _, e in items]
        results.append({
            "restaurant_id": r.id, "name": r.name, "cuisine": r.cuisine, "rating": r.rating, "is_open": r.is_open,
            "open_hours": r.open_hours, "description": r.safe_description,
            "match_type": "name_exact" if name_exact else ("dish_or_cuisine" if (tokens or cuisine) else "all"),
            "eta_minutes_min": min(etas), "eta_minutes_max": max(etas), "safe_dish_count": len(items),
            "top_dishes": [dish_public(d, e) for d, e in items[:TOP_DISHES_PER_RESTAURANT]],
            "_rank": policy.rank_key(items[0][0], items[0][1], spice_range),
        })
    results.sort(key=lambda x: x["_rank"])
    for r in results:
        r.pop("_rank")
    return {
        "city": profile.city,
        "applied_constraints": {**constraints.as_dict(), "profile_diet": profile.diet,
                                "profile_allergens": sorted(profile.allergens),
                                "profile_budget_inr": profile.budget_inr},
        "ordering_blocked": bool(profile.untracked_allergens),
        "blocked_reasons": (["ALLERGEN_UNVERIFIABLE: " + ", ".join(profile.untracked_allergens)]
                            if profile.untracked_allergens else []),
        "results": results[: max(1, min(args.limit, 20))],
        "name_suggestions": suggestions,
        "matched_unsafe": unsafe,
        "excluded_summary": dict(sorted(excluded.items())),
        "warnings": warnings,
    }


async def get_menu(user_id: str, restaurant_id: str) -> dict[str, Any]:
    async with transaction() as conn:
        profile = await load_profile(conn, user_id)
        cart = await read_cart(conn, user_id)
        restaurant = await catalogue.get_restaurant(conn, restaurant_id)
        if restaurant is None:
            raise DomainError("RESTAURANT_NOT_FOUND", f"No restaurant with id {restaurant_id}.", {"restaurant_id": restaurant_id})
        dishes = await catalogue.dishes_of_restaurant(conn, restaurant_id)
    out = []
    for d in dishes:
        violations = policy.evaluate_dish(profile, cart.constraints, d)
        eta = eta_service.dish_eta(d.prep_minutes, policy.distance_to(profile, d))
        out.append({**dish_public(d, eta), "orderable": not violations, "blocked_reasons": [v.to_dict() for v in violations]})
    return {
        "restaurant": {"restaurant_id": restaurant.id, "name": restaurant.name, "cuisine": restaurant.cuisine,
                       "city": restaurant.city, "rating": restaurant.rating, "is_open": restaurant.is_open,
                       "open_hours": restaurant.open_hours, "description": restaurant.safe_description},
        "dishes": out,
        "ordering_blocked": bool(profile.untracked_allergens),
    }
