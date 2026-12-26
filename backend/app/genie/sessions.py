"""Genie session persistence.

A turn owns a session through a lease, not a row lock held for the whole turn:
  1. acquire: one short transaction sets lease_owner/lease_expires_at if the client's version matches and no
     live lease exists (an expired lease left by a crashed worker is taken over);
  2. the agent runs with no database connection held (LLM and MCP calls happen here);
  3. commit: one short transaction writes the new state only if this turn still owns the lease and the version
     is unchanged, bumps the version and clears the lease.
release() clears the lease after a failed turn. Every step is a single conditional UPDATE, so it is safe across
workers and processes; no in-memory lock is involved.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.database import transaction
from app.domain.errors import DomainError

MAX_STORED_TURNS = 40


@dataclass
class SessionState:
    id: str
    user_id: str
    version: int
    state: str = "IDLE"
    pending: dict[str, Any] = field(default_factory=dict)
    history: list[dict[str, str]] = field(default_factory=list)
    lease_owner: str | None = None

    def public(self) -> dict[str, Any]:
        return {"session_id": self.id, "version": self.version, "state": self.state, "history": self.history,
                "constraints": self.pending.get("constraints", {})}


def _parse_id(session_id: str) -> str:
    try:
        return str(uuid.UUID(session_id))
    except (ValueError, TypeError):
        raise DomainError("SESSION_NOT_FOUND", "No such session.") from None


def _from_row(row: Any, user_id: str) -> SessionState:
    return SessionState(str(row["id"]), user_id, int(row["version"]), row["state"], dict(row["pending"]),
                        list(row["history"]), str(row["lease_owner"]) if row["lease_owner"] else None)


async def create_session(user_id: str) -> SessionState:
    async with transaction() as conn:
        sid = (await conn.execute(text("INSERT INTO genie_sessions (user_id, state) VALUES (:u, 'IDLE') RETURNING id"),
                                  {"u": user_id})).scalar_one()
    return SessionState(str(sid), user_id, 0)


async def load_session(conn: AsyncConnection, user_id: str, session_id: str) -> SessionState:
    row = (await conn.execute(text("SELECT * FROM genie_sessions WHERE id = :id AND user_id = :u"),
                              {"id": _parse_id(session_id), "u": user_id})).mappings().first()
    if row is None:
        raise DomainError("SESSION_NOT_FOUND", "No such session.")
    return _from_row(row, user_id)


async def get_session(user_id: str, session_id: str) -> SessionState:
    async with transaction() as conn:
        return await load_session(conn, user_id, session_id)


async def acquire(user_id: str, session_id: str, expected_version: int, ttl_seconds: float) -> SessionState:
    """Take the turn lease. Raises SESSION_CONFLICT (stale version) or SESSION_BUSY (another live turn)."""
    sid = _parse_id(session_id)
    owner = str(uuid.uuid4())
    async with transaction() as conn:
        row = (await conn.execute(text(
            "UPDATE genie_sessions SET lease_owner = :o, lease_expires_at = now() + make_interval(secs => :ttl) "
            "WHERE id = :id AND user_id = :u AND version = :v "
            "AND (lease_owner IS NULL OR lease_expires_at <= now()) RETURNING *"),
            {"o": owner, "ttl": ttl_seconds, "id": sid, "u": user_id, "v": expected_version})).mappings().first()
        if row is not None:
            return _from_row(row, user_id)
        current = await load_session(conn, user_id, sid)
    if current.version != expected_version:
        raise DomainError("SESSION_CONFLICT", "This chat changed in another tab. Reload and try again.",
                          {"current_version": current.version})
    raise DomainError("SESSION_BUSY", "Genie is still answering your previous message. Try again in a moment.",
                      {"current_version": current.version})


async def commit(s: SessionState, expected_version: int) -> int:
    """Persist the turn's result if this turn still owns the lease; clears the lease and bumps the version."""
    async with transaction() as conn:
        version = (await conn.execute(text(
            "UPDATE genie_sessions SET state = :st, pending = CAST(:p AS jsonb), history = CAST(:h AS jsonb), "
            "version = version + 1, updated_at = now(), lease_owner = NULL, lease_expires_at = NULL "
            "WHERE id = :id AND lease_owner = :o AND version = :v RETURNING version"),
            {"st": s.state, "p": json.dumps(s.pending), "h": json.dumps(s.history[-MAX_STORED_TURNS:]), "id": s.id,
             "o": s.lease_owner, "v": expected_version})).scalar_one_or_none()
    if version is None:
        raise DomainError("SESSION_CONFLICT", "This turn took too long and the chat moved on. Reload and try again.")
    s.version = int(version)
    s.lease_owner = None
    return s.version


async def release(s: SessionState) -> None:
    """Drop the lease after a failed turn (no state change). A lease that already expired is left alone."""
    if not s.lease_owner:
        return
    async with transaction() as conn:
        await conn.execute(text("UPDATE genie_sessions SET lease_owner = NULL, lease_expires_at = NULL "
                                "WHERE id = :id AND lease_owner = :o"), {"id": s.id, "o": s.lease_owner})
    s.lease_owner = None
