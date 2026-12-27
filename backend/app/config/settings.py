"""Application settings. Every variable here is documented in .env.example."""

from __future__ import annotations

import base64
from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DATA_DIR = REPO_ROOT / "data" / "source" / "original"
PROVIDERS = {"fake", "gemini", "groq"}
LOOPBACK_HOSTS = ["127.0.0.1:*", "localhost:*"]  # Genie calls its own /mcp over loopback


def normalize_database_url(url: str) -> str:
    """Railway and Heroku style URLs (postgres://, postgresql://) → the psycopg 3 driver URL SQLAlchemy needs.
    Only the scheme changes; credentials, host, query parameters and SSL options are kept byte for byte."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Infrastructure
    database_url: str = "postgresql+psycopg://postgres@127.0.0.1:5432/twiggy"
    public_base_url: str = "http://127.0.0.1:8000"
    internal_mcp_url: str = "http://127.0.0.1:8000/mcp"
    allowed_origins: str = "http://127.0.0.1:8000,http://localhost:8000,http://localhost:5173,http://localhost:6274"
    allowed_hosts: str = "127.0.0.1:*,localhost:*"
    db_pool_size: int = 5
    db_max_overflow: int = 5
    max_request_body_bytes: int = 65536
    log_level: str = "INFO"
    # Single dataset root for seeding, audits and the eval oracle. DATASET_DIR is accepted as a legacy alias.
    dataset_dir: Path = Field(default=DEFAULT_DATA_DIR, validation_alias=AliasChoices("TWIGGY_DATA_DIR", "DATASET_DIR"))
    static_dir: Path = REPO_ROOT / "frontend" / "dist"

    # Security
    admin_token: str = ""
    token_ttl_days: int = 30
    confirmation_hmac_keys: str = ""  # "v1:<base64 32 bytes>[,v0:<base64>]"
    confirmation_hmac_active_kid: str = "v1"
    rate_limit_eval_token_per_min: int = 300
    rate_limit_mcp_per_min: int = 600
    rate_limit_login_per_min: int = 10

    # Business rules
    confirmation_ttl_seconds: int = 600
    reconfirmation_ttl_seconds: int = 300
    high_value_threshold_inr: int = 2000
    travel_speed_kmph: float = 25.0
    max_delivery_km: float = 30.0
    sim_time_scale: float = Field(default=0.1, gt=0)
    # Real seconds an order stays cancellable (PLACED/ACCEPTED) whatever the time scale, so an MCP client or
    # agent that cancels right after placing is not beaten by an accelerated simulator.
    cancel_window_seconds: int = Field(default=120, ge=1, le=3600)

    # LLM
    llm_provider: str = "fake"  # fake | gemini | groq
    gemini_api_key: str = ""
    gemini_model: str = ""  # must be set explicitly and verified with scripts/check_gemini.py
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-20b"  # verify with scripts/check_groq.py
    llm_timeout_seconds: float = 15.0
    llm_max_retries: int = Field(default=1, ge=0, le=3)
    llm_fallback_to_rules: bool = True  # on a provider failure, use the deterministic extractor instead
    fake_llm_delay_ms: int = Field(default=0, ge=0)  # test hook: simulates model latency

    # Genie turns
    genie_turn_timeout_seconds: float = Field(default=90.0, gt=0)
    mcp_call_timeout_seconds: float = Field(default=20.0, gt=0)

    @field_validator("llm_provider")
    @classmethod
    def _provider(cls, v: str) -> str:
        v = v.strip().lower()
        if v not in PROVIDERS:
            raise ValueError(f"LLM_PROVIDER must be one of {sorted(PROVIDERS)}")
        return v

    @field_validator("database_url")
    @classmethod
    def _db_url(cls, v: str) -> str:
        return normalize_database_url(v.strip())

    @property
    def origin_list(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    @property
    def host_list(self) -> list[str]:
        hosts = [h.strip() for h in self.allowed_hosts.split(",") if h.strip()]
        return hosts + [h for h in LOOPBACK_HOSTS if h not in hosts]

    def hmac_keys(self) -> dict[str, bytes]:
        keys: dict[str, bytes] = {}
        for item in self.confirmation_hmac_keys.split(","):
            item = item.strip()
            if not item:
                continue
            kid, _, b64 = item.partition(":")
            raw = base64.b64decode(b64)
            if len(raw) < 32:
                raise ValueError(f"HMAC key {kid} must be at least 32 bytes")
            keys[kid.strip()] = raw
        return keys


@lru_cache
def get_settings() -> Settings:
    return Settings()
