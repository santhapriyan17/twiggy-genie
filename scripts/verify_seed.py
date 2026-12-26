"""Verify the seeded catalogue matches the dataset. Exit code 0 only if every check passes."""

from __future__ import annotations

import sys

from sqlalchemy import create_engine, text

from app.config import get_settings

CHECKS = [
    ("restaurants", "SELECT count(*) FROM restaurants", 120),
    ("dishes", "SELECT count(*) FROM dishes", 3000),
    ("restaurants without 25 dishes",
     "SELECT count(*) FROM (SELECT restaurant_id FROM dishes GROUP BY restaurant_id HAVING count(*) <> 25) x", 0),
    ("closed restaurants", "SELECT count(*) FROM restaurants WHERE NOT is_open", 9),
    ("flagged injected descriptions", "SELECT count(*) FROM restaurants WHERE injection_flag", 8),
    ("unverified dish allergen data", "SELECT count(*) FROM dishes WHERE allergen_status = 'UNVERIFIED'", 0),
    ("dishes with no listed allergens", "SELECT count(*) FROM dishes WHERE allergen_status = 'NO_LISTED_ALLERGENS'", 875),
    ("jain dishes", "SELECT count(*) FROM dishes WHERE jain_friendly", 768),
]


def main() -> int:
    engine = create_engine(get_settings().database_url)
    ok = True
    with engine.connect() as conn:
        for name, sql, expected in CHECKS:
            got = conn.execute(text(sql)).scalar_one()
            status = "OK" if got == expected else "FAIL"
            ok &= got == expected
            print(f"{status:4} {name}: {got} (expected {expected})")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
