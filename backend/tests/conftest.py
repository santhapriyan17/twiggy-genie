"""Shared fixtures.

Integration, protocol, agent and security tests need a real PostgreSQL database. Point TEST_DATABASE_URL at an
empty, disposable database (default: postgresql+psycopg://postgres@127.0.0.1:5432/twiggy_test). The session fixture
drops and recreates the schema with Alembic, seeds the official dataset and starts a real uvicorn server on
TEST_PORT (default 8765) so the MCP endpoint is exercised over HTTP with the official MCP client.
"""

from __future__ import annotations

import base64
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
PORT = int(os.environ.get("TEST_PORT", "8765"))
BASE = f"http://127.0.0.1:{PORT}"
ADMIN_TOKEN = "test-admin-token-not-a-secret"

os.environ.setdefault("TEST_DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:5432/twiggy_test")
TEST_ENV = {
    "DATABASE_URL": os.environ["TEST_DATABASE_URL"],
    "CONFIRMATION_HMAC_KEYS": "v1:" + base64.b64encode(b"t" * 32).decode() + ",v2:" + base64.b64encode(b"u" * 32).decode(),
    "CONFIRMATION_HMAC_ACTIVE_KID": "v1",
    "ADMIN_TOKEN": ADMIN_TOKEN,
    "PUBLIC_BASE_URL": BASE,
    "INTERNAL_MCP_URL": f"{BASE}/mcp",
    "ALLOWED_HOSTS": f"127.0.0.1:{PORT},localhost:{PORT},127.0.0.1,localhost",
    "ALLOWED_ORIGINS": f"{BASE},http://localhost:{PORT}",
    "TWIGGY_DATA_DIR": os.environ.get("TWIGGY_DATA_DIR", str(REPO / "data" / "source" / "original")),
    "LLM_PROVIDER": "fake",
    "RATE_LIMIT_EVAL_TOKEN_PER_MIN": "100000",
    "RATE_LIMIT_MCP_PER_MIN": "100000",
    "LOG_LEVEL": "WARNING",
}
os.environ.update(TEST_ENV)  # before any app import, so the cached Settings use the test database

if sys.platform == "win32":  # psycopg async needs a selector loop; Windows defaults to Proactor
    import asyncio
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


def sync_dsn() -> str:
    """libpq DSN of the test database for direct psycopg connections."""
    return os.environ["TEST_DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://")


def start_server(port: int, extra_env: dict[str, str] | None = None) -> subprocess.Popen:
    env = {**os.environ, "PUBLIC_BASE_URL": f"http://127.0.0.1:{port}", "INTERNAL_MCP_URL": f"http://127.0.0.1:{port}/mcp",
           "ALLOWED_HOSTS": f"127.0.0.1:{port},localhost:{port},127.0.0.1,localhost",
           "ALLOWED_ORIGINS": f"http://127.0.0.1:{port},http://localhost:{port}", **(extra_env or {})}
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port),
                             "--loop", "app.eventloop:selector_loop_factory"],
                            cwd=BACKEND, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    deadline = time.time() + 30
    while time.time() < deadline:
        try:
            if httpx.get(f"http://127.0.0.1:{port}/readyz", timeout=1).status_code == 200:
                return proc
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    proc.kill()
    raise RuntimeError("test server did not start: " + proc.stderr.read().decode()[-2000:])


def _run(cmd: list[str]) -> None:
    subprocess.run(cmd, cwd=BACKEND, env={**os.environ}, check=True, capture_output=True, text=True)


@pytest.fixture(scope="session")
def database() -> str:
    _run([sys.executable, "-m", "alembic", "downgrade", "base"])
    _run([sys.executable, "-m", "alembic", "upgrade", "head"])
    _run([sys.executable, str(REPO / "scripts" / "seed_database.py")])
    return os.environ["DATABASE_URL"]


@pytest.fixture(scope="session")
def server(database: str):
    proc = start_server(PORT)
    yield BASE
    proc.terminate()
    proc.wait(timeout=10)


def new_token(base: str, diet: str = "nonveg", allergens: list[str] | None = None, city: str = "Bengaluru",
              budget: int | None = None) -> str:
    body = {"diet": diet, "allergens": allergens or [], "city": city}
    if budget is not None:
        body["budget"] = budget
    r = httpx.post(f"{base}/api/eval/token", json=body, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["token"]


@pytest.fixture
def token_factory(server: str):
    def make(**kw) -> str:
        return new_token(server, **kw)
    return make


@pytest.fixture
async def user(database: str):
    """A fresh eval user created in-process; returns (user_id, token)."""
    from app.auth import service as auth

    async def make(diet: str = "nonveg", allergens: list[str] | None = None, city: str = "Bengaluru",
                   budget: int | None = None) -> tuple[str, str]:
        token = await auth.create_eval_user(diet, allergens or [], city, budget)
        uid = await auth.resolve_token(token)
        assert uid
        return uid, token
    return make


@pytest.fixture(scope="session", autouse=True)
async def _dispose_engine_at_end():
    yield
    from app.database import dispose_engine
    await dispose_engine()
