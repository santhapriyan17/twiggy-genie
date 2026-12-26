"""Users, tokens and profiles."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.auth import passwords, tokens
from app.catalogue import eta as eta_service
from app.catalogue import repository as catalogue
from app.config import get_settings
from app.database import transaction
from app.domain import allergens as allergen_dict
from app.domain.errors import DomainError
from app.domain.models import Profile
from app.domain.vocab import CITIES
from app.observability.audit import audit

DIETS = ("veg", "jain", "eggetarian", "nonveg")
MAX_ALLERGEN_INPUTS = 20


def _validate_profile_fields(diet: str, city: str, budget: int | None, allergen_inputs: list[str]) -> None:
    if diet not in DIETS:
        raise DomainError("INVALID_REQUEST", "diet must be one of veg, jain, eggetarian, nonveg", {"field": "diet"})
    if city not in CITIES:
        raise DomainError("INVALID_REQUEST", f"city must be one of {', '.join(CITIES)}", {"field": "city"})
    if budget is not None and budget <= 0:
        raise DomainError("INVALID_REQUEST", "budget must be a positive integer", {"field": "budget"})
    if len(allergen_inputs) > MAX_ALLERGEN_INPUTS:
        raise DomainError("INVALID_REQUEST", f"at most {MAX_ALLERGEN_INPUTS} allergens", {"field": "allergens"})


async def _issue_token(conn: AsyncConnection, user_id: str, kind: str) -> str:
    token = tokens.new_token()
    ttl = timedelta(days=get_settings().token_ttl_days)
    await conn.execute(text("INSERT INTO auth_tokens (token_hash, user_id, kind, expires_at) "
                            "VALUES (:h, :u, :k, now() + :ttl)"),
                       {"h": tokens.sha256(token), "u": user_id, "k": kind, "ttl": ttl})
    return token


def _require_pair(lat: float | None, lng: float | None) -> None:
    if (lat is None) != (lng is None):
        raise DomainError("INVALID_REQUEST", "delivery_lat and delivery_lng must be given together.",
                          {"field": "delivery_lat" if lat is None else "delivery_lng"})


async def _create_profile(conn: AsyncConnection, user_id: str, diet: str, city: str, budget: int | None,
                          allergen_inputs: list[str], address_line: str | None,
                          lat: float | None, lng: float | None) -> None:
    _require_pair(lat, lng)
    resolved = allergen_dict.resolve(allergen_inputs)
    if lat is not None and lng is not None:
        eta_service.validate_coordinates(lat, lng)
        source = "user_supplied"
        line = address_line or f"Pinned location ({lat:.5f}, {lng:.5f})"
    else:
        lat, lng = await catalogue.city_centroid(conn, city)
        source = "city_centroid"
        line = address_line or f"Approximate location: {city} city centre"
    await conn.execute(text(
        "INSERT INTO user_profiles (user_id, city, diet, allergens, untracked_allergens, allergen_inputs, "
        "alias_version, budget_inr, address_line, delivery_lat, delivery_lng, delivery_point_source) "
        "VALUES (:u, :city, :diet, :al, :un, :inp, :av, :b, :line, :lat, :lng, :src)"),
        {"u": user_id, "city": city, "diet": diet, "al": sorted(resolved.canonical), "un": resolved.untracked_terms,
         "inp": list(allergen_inputs), "av": allergen_dict.get_dictionary().version, "b": budget, "line": line,
         "lat": lat, "lng": lng, "src": source})
    await conn.execute(text("INSERT INTO carts (user_id) VALUES (:u)"), {"u": user_id})


async def create_eval_user(diet: str, allergen_inputs: list[str], city: str, budget: int | None) -> str:
    _validate_profile_fields(diet, city, budget, allergen_inputs)
    async with transaction() as conn:
        uid = (await conn.execute(text("INSERT INTO users (kind) VALUES ('eval') RETURNING id"))).scalar_one()
        await _create_profile(conn, str(uid), diet, city, budget, allergen_inputs, None, None, None)
        token = await _issue_token(conn, str(uid), "eval")
        await audit(conn, str(uid), "rest", "eval_token", None, "ok", {})
    return token


async def signup(email: str, password: str, diet: str, allergen_inputs: list[str], city: str, budget: int | None,
                 address_line: str | None, lat: float | None, lng: float | None) -> str:
    _validate_profile_fields(diet, city, budget, allergen_inputs)
    if len(password) < 8:
        raise DomainError("INVALID_REQUEST", "password must be at least 8 characters", {"field": "password"})
    async with transaction() as conn:
        exists = (await conn.execute(text("SELECT 1 FROM users WHERE lower(email) = lower(:e)"), {"e": email})).first()
        if exists:
            raise DomainError("EMAIL_TAKEN", "an account with this email already exists")
        uid = (await conn.execute(text("INSERT INTO users (kind, email, password_hash) VALUES ('registered', :e, :p) "
                                       "RETURNING id"), {"e": email, "p": passwords.hash_password(password)})).scalar_one()
        await _create_profile(conn, str(uid), diet, city, budget, allergen_inputs, address_line, lat, lng)
        return await _issue_token(conn, str(uid), "session")


async def login(email: str, password: str) -> str:
    async with transaction() as conn:
        row = (await conn.execute(text("SELECT id, password_hash FROM users WHERE lower(email) = lower(:e)"),
                                  {"e": email})).mappings().first()
        if not row or not row["password_hash"] or not passwords.verify_password(row["password_hash"], password):
            raise DomainError("UNAUTHORIZED", "invalid email or password")
        return await _issue_token(conn, str(row["id"]), "session")


async def resolve_token(token: str) -> str | None:
    """Return the user id for a valid, unexpired, unrevoked token."""
    if not token or not token.startswith(tokens.TOKEN_PREFIX) or len(token) > 200:
        return None
    async with transaction() as conn:
        uid = (await conn.execute(text("SELECT user_id FROM auth_tokens WHERE token_hash = :h AND revoked_at IS NULL "
                                       "AND expires_at > now()"), {"h": tokens.sha256(token)})).scalar_one_or_none()
    return str(uid) if uid else None


def _profile(m: Any) -> Profile:
    return Profile(
        user_id=str(m["user_id"]), version=int(m["version"]), city=m["city"], diet=m["diet"],
        allergens=frozenset(m["allergens"]), untracked_allergens=tuple(m["untracked_allergens"]),
        alias_version=m["alias_version"], budget_inr=m["budget_inr"], address_line=m["address_line"],
        delivery_lat=float(m["delivery_lat"]), delivery_lng=float(m["delivery_lng"]),
        delivery_point_source=m["delivery_point_source"],
    )


async def load_profile(conn: AsyncConnection, user_id: str, lock: str | None = None) -> Profile:
    suffix = {None: "", "share": " FOR SHARE", "update": " FOR UPDATE"}[lock]
    row = (await conn.execute(text(f"SELECT * FROM user_profiles WHERE user_id = :u{suffix}"), {"u": user_id})).mappings().first()
    if not row:
        raise DomainError("UNAUTHORIZED", "no profile for this user")
    return _profile(row)


def profile_public(p: Profile, allergen_inputs: list[str] | None = None) -> dict[str, Any]:
    return {
        "version": p.version, "city": p.city, "diet": p.diet, "allergens": sorted(p.allergens),
        "untracked_allergens": list(p.untracked_allergens), "allergen_dictionary_version": p.alias_version,
        "budget_inr": p.budget_inr, "address_line": p.address_line, "delivery_point_source": p.delivery_point_source,
        "ordering_blocked": bool(p.untracked_allergens),
    }


async def get_profile(user_id: str) -> dict[str, Any]:
    async with transaction() as conn:
        return profile_public(await load_profile(conn, user_id))


async def update_profile(user_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    """Apply profile changes and bump the version (invalidates outstanding confirmations)."""
    async with transaction() as conn:
        p = await load_profile(conn, user_id, lock="update")
        diet = changes.get("diet", p.diet)
        budget = changes["budget_inr"] if "budget_inr" in changes else p.budget_inr
        allergen_inputs = changes.get("allergens")
        _validate_profile_fields(diet, p.city, budget, allergen_inputs or [])
        params: dict[str, Any] = {"u": user_id, "diet": diet, "b": budget}
        sets = ["diet = :diet", "budget_inr = :b"]
        if allergen_inputs is not None:
            resolved = allergen_dict.resolve(allergen_inputs)
            sets += ["allergens = :al", "untracked_allergens = :un", "allergen_inputs = :inp", "alias_version = :av"]
            params.update(al=sorted(resolved.canonical), un=resolved.untracked_terms, inp=list(allergen_inputs),
                          av=allergen_dict.get_dictionary().version)
        lat, lng = changes.get("delivery_lat"), changes.get("delivery_lng")
        _require_pair(lat, lng)
        # The address text and the delivery point always change together, so a preview never shows one place while
        # the ETA is computed for another. Without coordinates there is no geocoding: the point falls back to the city
        # centre and is labelled approximate.
        if lat is not None and lng is not None:
            eta_service.validate_coordinates(lat, lng)
            sets += ["delivery_lat = :lat", "delivery_lng = :lng", "delivery_point_source = 'user_supplied'",
                     "address_line = :line"]
            params.update(lat=lat, lng=lng, line=changes.get("address_line") or f"Pinned location ({lat:.5f}, {lng:.5f})")
        elif changes.get("address_line"):
            c_lat, c_lng = await catalogue.city_centroid(conn, p.city)
            sets += ["address_line = :line", "delivery_lat = :lat", "delivery_lng = :lng",
                     "delivery_point_source = 'city_centroid'"]
            params.update(line=changes["address_line"], lat=c_lat, lng=c_lng)
        await conn.execute(text(f"UPDATE user_profiles SET {', '.join(sets)}, version = version + 1, updated_at = now() "
                                "WHERE user_id = :u"), params)
        await audit(conn, user_id, "rest", "update_profile", None, "ok", {"fields": sorted(changes)})
        return profile_public(await load_profile(conn, user_id))
