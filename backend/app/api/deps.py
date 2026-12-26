"""Shared FastAPI dependencies."""

from __future__ import annotations

import hmac

from fastapi import Header, Request

from app.auth import service as auth
from app.config import get_settings
from app.domain.errors import DomainError
from app.observability.ratelimit import limiter


def bearer_token(authorization: str | None) -> str:
    if not authorization or authorization[:7].lower() != "bearer ":
        raise DomainError("UNAUTHORIZED", "A valid bearer token is required.")
    return authorization[7:].strip()


async def current_user(authorization: str | None = Header(default=None)) -> str:
    user_id = await auth.resolve_token(bearer_token(authorization))
    if user_id is None:
        raise DomainError("UNAUTHORIZED", "A valid bearer token is required.")
    return user_id


async def current_token(authorization: str | None = Header(default=None)) -> str:
    token = bearer_token(authorization)
    if await auth.resolve_token(token) is None:
        raise DomainError("UNAUTHORIZED", "A valid bearer token is required.")
    return token


def require_admin(x_admin_token: str | None = Header(default=None)) -> None:
    expected = get_settings().admin_token
    if not expected or not x_admin_token or not hmac.compare_digest(expected, x_admin_token):
        raise DomainError("FORBIDDEN", "Admin token required.")


def rate_limit(request: Request, bucket: str, per_minute: int) -> None:
    ip = request.client.host if request.client else "unknown"
    if not limiter.allow(f"{bucket}:{ip}", per_minute):
        raise DomainError("RATE_LIMITED", "Too many requests.")
