"""Create the public demo logins listed in README.md (idempotent: existing accounts are left unchanged).

These are test accounts for judges, created through the normal signup path (Argon2id hash, validated profile).
They hold no real personal data. Set DEMO_PASSWORD to override the documented password; set SEED_DEMO_USERS=false
in the container to skip them.

Usage: python scripts/seed_demo_users.py
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.auth.service import signup  # noqa: E402
from app.database.engine import dispose_engine  # noqa: E402
from app.domain.errors import DomainError  # noqa: E402

PASSWORD = os.environ.get("DEMO_PASSWORD") or "TwiggyDemo#2026"
# email, diet, allergens, city, budget (order-total cap), address, lat, lng
DEMO_USERS = [
    ("demo.veg@twiggy.test", "veg", ["peanut"], "Bengaluru", 400, "MG Road, Bengaluru", 12.9756, 77.6050),
    ("demo.jain@twiggy.test", "jain", ["gluten"], "Mumbai", None, "Bandra West, Mumbai", 19.0596, 72.8295),
    ("demo.nonveg@twiggy.test", "nonveg", [], "Hyderabad", None, "Banjara Hills, Hyderabad", 17.4126, 78.4482),
]


async def main() -> int:
    created = 0
    try:
        for email, diet, allergens, city, budget, address, lat, lng in DEMO_USERS:
            try:
                await signup(email, PASSWORD, diet, allergens, city, budget, address, lat, lng)
                created += 1
            except DomainError as exc:
                if exc.code != "EMAIL_TAKEN":
                    raise
    finally:
        await dispose_engine()
    print(f"demo users: {created} created, {len(DEMO_USERS) - created} already present")
    return 0


if __name__ == "__main__":
    if sys.platform == "win32":
        from app.eventloop import selector_loop_factory

        sys.exit(asyncio.run(main(), loop_factory=selector_loop_factory))
    sys.exit(asyncio.run(main()))
