"""Append-only audit trail (one row per state-changing or security-relevant action)."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


async def audit(conn: AsyncConnection, user_id: str | None, surface: str, action: str, target: str | None,
                outcome: str, detail: dict[str, Any]) -> None:
    await conn.execute(text("INSERT INTO audit_log (user_id, surface, action, target, outcome, detail) "
                            "VALUES (:u, :s, :a, :t, :o, CAST(:d AS jsonb))"),
                       {"u": user_id, "s": surface, "a": action, "t": target, "o": outcome,
                        "d": json.dumps(detail, default=str)})
