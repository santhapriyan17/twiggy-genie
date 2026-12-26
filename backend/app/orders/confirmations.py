"""Confirmation identifiers and snapshots.

Preview ID:        'cf_' + base64url(32 random bytes)         (unpredictable, stored only as SHA-256)
Reconfirmation ID: 'rc_<kid>_' + base64url(HMAC-SHA256(key[kid], b'rc|' + preview_hash + snapshot_hash))
  Deterministic from the consumed preview and the exact snapshot it displayed, so a retry returns the
  same ID without storing it in plain text. The key id is persisted on the row; rotating keys keeps old
  IDs verifiable while the old key stays configured. An expired reconfirmation is never re-issued.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
from typing import Any

from app.auth.tokens import b64url, sha256
from app.config import get_settings
from app.domain.errors import DomainError
from app.domain.models import CartConstraints, CartLine, Profile

PREVIEW_PREFIX = "cf_"
RECONFIRM_PREFIX = "rc_"
CONFIRMATION_PATTERN = r"^(cf_[A-Za-z0-9_-]{43}|rc_v[0-9]{1,3}_[A-Za-z0-9_-]{43})$"
_CONFIRMATION_RE = re.compile(CONFIRMATION_PATTERN)


def new_preview_id() -> str:
    return PREVIEW_PREFIX + b64url(secrets.token_bytes(32))


def reconfirmation_id(kid: str, preview_hash: bytes, snapshot_hash: bytes) -> str:
    keys = get_settings().hmac_keys()
    if kid not in keys:
        raise DomainError("CONFIRMATION_INVALID", "This reconfirmation can no longer be verified.")
    mac = hmac.new(keys[kid], b"rc|" + preview_hash + snapshot_hash, hashlib.sha256).digest()
    return f"{RECONFIRM_PREFIX}{kid}_{b64url(mac)}"


def active_kid() -> str:
    s = get_settings()
    if s.confirmation_hmac_active_kid not in s.hmac_keys():
        raise RuntimeError("CONFIRMATION_HMAC_ACTIVE_KID is not present in CONFIRMATION_HMAC_KEYS")
    return s.confirmation_hmac_active_kid


def id_hash(confirmation_id: str) -> bytes:
    if not isinstance(confirmation_id, str) or not _CONFIRMATION_RE.match(confirmation_id):
        raise DomainError("CONFIRMATION_INVALID", "This confirmation ID is not valid.")
    return sha256(confirmation_id)


def build_snapshot(profile: Profile, constraints: CartConstraints, lines: list[CartLine],
                   total_inr: int, eta_minutes: int | None) -> dict[str, Any]:
    r = lines[0].dish.restaurant
    return {
        "restaurant": {"restaurant_id": r.id, "name": r.name},
        "lines": sorted(({"dish_id": ln.dish.id, "name": ln.dish.name, "unit_price_inr": ln.dish.price_inr,
                          "quantity": ln.quantity, "line_total_inr": ln.line_total_inr, "veg_type": ln.dish.veg_type,
                          "jain_friendly": ln.dish.jain_friendly} for ln in lines),
                        key=lambda x: x["dish_id"]),
        "total_inr": total_inr,
        "eta_minutes": eta_minutes,
        "delivery": {"address_line": profile.address_line, "lat": profile.delivery_lat, "lng": profile.delivery_lng,
                     "source": profile.delivery_point_source},
        "constraints": constraints.as_dict(),
    }


def snapshot_hash(snapshot: dict[str, Any]) -> bytes:
    canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).digest()
