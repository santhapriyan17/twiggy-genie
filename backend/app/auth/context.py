"""Per-request authenticated identity, set by middleware and read by MCP tool handlers."""

from __future__ import annotations

from contextvars import ContextVar

current_user_id: ContextVar[str | None] = ContextVar("current_user_id", default=None)
current_bearer_token: ContextVar[str | None] = ContextVar("current_bearer_token", default=None)


def require_user_id() -> str:
    uid = current_user_id.get()
    if uid is None:
        raise RuntimeError("no authenticated user in context")
    return uid
