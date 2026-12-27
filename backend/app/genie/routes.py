"""Genie REST endpoints. A turn streams Server-Sent Events: trace, cart, preview, order, usage, message_delta,
message and done.

Concurrency: the turn takes a database lease on the session in one short transaction, runs the agent (LLM and MCP
calls) with no database connection held, then commits the new state in a second short transaction that checks the
lease and the version. A stale session_version gets SESSION_CONFLICT; a second message while a turn is running
gets SESSION_BUSY. The turn is bounded by GENIE_TURN_TIMEOUT_SECONDS and the lease outlives it by a margin, so a
crashed worker's lease expires and the session recovers on the next message.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.deps import current_token, current_user
from app.config import get_settings
from app.domain.errors import DomainError
from app.genie import memory, sessions
from app.genie.agent import GenieAgent
from app.genie.gateway import MCPGateway
from app.llm.base import get_llm_client

router = APIRouter(prefix="/api/genie")
log = logging.getLogger("twiggy.genie")
LEASE_MARGIN_SECONDS = 30.0


class MessageBody(BaseModel):
    text: Annotated[str, Field(min_length=1, max_length=1000)]
    session_version: Annotated[int, Field(ge=0)]


@router.post("/sessions")
async def new_session(user_id: str = Depends(current_user)) -> dict[str, Any]:
    return (await sessions.create_session(user_id)).public()


@router.get("/sessions/{session_id}")
async def read_session(session_id: str, user_id: str = Depends(current_user)) -> dict[str, Any]:
    return (await sessions.get_session(user_id, session_id)).public()


@router.get("/usual")
async def read_usual(user_id: str = Depends(current_user)) -> dict[str, Any]:
    """G2: the signed-in user's usual order (names and quantities only), for the 'Your usual from …?' chip."""
    return {"usual": memory.public(await memory.usual_order(user_id))}


def _sse(event: dict[str, Any]) -> bytes:
    return f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False, default=str)}\n\n".encode()


async def run_turn(user_id: str, token: str, session_id: str, text: str, version: int) -> AsyncIterator[dict[str, Any]]:
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    settings = get_settings()

    async def emit(event: dict[str, Any]) -> None:
        await queue.put(event)

    async def worker() -> None:
        s: sessions.SessionState | None = None
        try:
            s = await sessions.acquire(user_id, session_id, version, settings.genie_turn_timeout_seconds + LEASE_MARGIN_SECONDS)
            # No database connection is held from here until commit(): the agent only talks to the LLM and to /mcp,
            # and every MCP tool opens and closes its own short transaction on the server side.
            async with MCPGateway(settings.internal_mcp_url, token, settings.mcp_call_timeout_seconds) as gw:
                await asyncio.wait_for(GenieAgent(gw, get_llm_client(), emit, lambda: memory.usual_order(user_id)).run(s, text),
                                       timeout=settings.genie_turn_timeout_seconds)
            new_version = await sessions.commit(s, version)
            await emit({"type": "done", "session_version": new_version, "state": s.state})
        except DomainError as e:
            await emit({"type": "error", **e.to_dict()})
        except TimeoutError:
            log.warning("genie turn timed out")
            await emit({"type": "error", "code": "AGENT_TIMEOUT", "details": {},
                        "message": "That took too long and nothing was ordered. Please try again."})
        except Exception:
            log.exception("genie turn failed")
            await emit({"type": "error", "code": "INTERNAL_ERROR", "message": "Internal error.", "details": {}})
        finally:
            if s is not None and s.lease_owner:
                try:
                    await sessions.release(s)
                except Exception:  # the lease expires on its own
                    log.exception("could not release genie session lease")
            await queue.put(None)

    task = asyncio.create_task(worker())
    try:
        while (item := await queue.get()) is not None:
            yield item
    finally:
        await task


@router.post("/sessions/{session_id}/messages")
async def post_message(session_id: str, body: MessageBody, user_id: str = Depends(current_user),
                       token: str = Depends(current_token)) -> StreamingResponse:
    await sessions.get_session(user_id, session_id)  # 404 before streaming starts

    async def stream() -> AsyncIterator[bytes]:
        async for event in run_turn(user_id, token, session_id, body.text, body.session_version):
            yield _sse(event)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
