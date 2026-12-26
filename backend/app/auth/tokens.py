"""Opaque bearer tokens: 'tg_' + base64url(32 random bytes). Only SHA-256 hashes are stored."""

from __future__ import annotations

import base64
import hashlib
import secrets

TOKEN_PREFIX = "tg_"
TOKEN_RANDOM_BYTES = 32


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def new_token() -> str:
    return TOKEN_PREFIX + b64url(secrets.token_bytes(TOKEN_RANDOM_BYTES))


def sha256(value: str | bytes) -> bytes:
    data = value.encode("utf-8") if isinstance(value, str) else value
    return hashlib.sha256(data).digest()


def log_id(token_hash: bytes) -> str:
    """Safe identifier for logs: first 8 hex chars of the hash."""
    return token_hash.hex()[:8]
