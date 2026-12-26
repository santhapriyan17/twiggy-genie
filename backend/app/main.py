"""ASGI entry point.

`app` is a small dispatcher: exactly "/mcp" (and "/mcp/") goes to the MCP Streamable HTTP app behind bearer
auth; everything else goes to FastAPI. Mounting the MCP app inside FastAPI produced a 307 redirect on
POST /mcp, which some MCP clients do not follow, so the dispatcher routes by exact path instead.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.types import Receive, Scope, Send

from app.api import admin, commerce, health
from app.config import get_settings
from app.database import dispose_engine
from app.domain.errors import DomainError
from app.genie import routes as genie_routes
from app.mcp.server import MCP_PATH, BearerAuthMiddleware, build_app, build_server
from app.observability.logging import configure_logging

log = logging.getLogger("twiggy")
settings = get_settings()
configure_logging(settings.log_level)

mcp_server = build_server()
mcp_asgi = BearerAuthMiddleware(build_app(mcp_server))


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    async with mcp_server.session_manager.run():
        yield
    await dispose_engine()


api = FastAPI(title="Twiggy Commerce API", version="1.0.0", lifespan=lifespan)
api.include_router(health.router)
api.include_router(commerce.router)
api.include_router(admin.router)
api.include_router(genie_routes.router)


@api.exception_handler(DomainError)
async def domain_error_handler(_: Request, exc: DomainError) -> JSONResponse:
    return JSONResponse({"error": exc.to_dict()}, status_code=exc.http_status)


@api.middleware("http")
async def body_limit(request: Request, call_next):  # type: ignore[no-untyped-def]
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > settings.max_request_body_bytes:
        return JSONResponse({"error": {"code": "INVALID_REQUEST", "message": "Request body too large.", "details": {}}},
                            status_code=413)
    return await call_next(request)


if settings.static_dir.is_dir() and (settings.static_dir / "index.html").is_file():
    api.mount("/assets", StaticFiles(directory=settings.static_dir / "assets", check_dir=False), name="assets")

    @api.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(settings.static_dir / "index.html")


async def app(scope: Scope, receive: Receive, send: Send) -> None:
    if scope["type"] == "http" and scope["path"] in (MCP_PATH, MCP_PATH + "/"):
        if scope["path"] != MCP_PATH:
            scope = dict(scope, path=MCP_PATH, raw_path=MCP_PATH.encode())
        await mcp_asgi(scope, receive, send)
        return
    await api(scope, receive, send)
