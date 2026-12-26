"""Liveness and readiness probes."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.database import transaction

router = APIRouter()

EXPECTED_RESTAURANTS = 120
EXPECTED_DISHES = 3000


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz")
async def readyz() -> JSONResponse:
    try:
        async with transaction() as conn:
            r = (await conn.execute(text("SELECT count(*) FROM restaurants"))).scalar_one()
            d = (await conn.execute(text("SELECT count(*) FROM dishes"))).scalar_one()
    except Exception:
        return JSONResponse({"status": "unavailable", "database": "unreachable"}, status_code=503)
    ready = r == EXPECTED_RESTAURANTS and d == EXPECTED_DISHES
    return JSONResponse({"status": "ready" if ready else "not_seeded", "restaurants": r, "dishes": d},
                        status_code=200 if ready else 503)
