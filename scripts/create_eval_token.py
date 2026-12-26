"""Create an evaluation token through the public endpoint and print it.

Usage: python scripts/create_eval_token.py --base-url https://<host> --diet veg --allergens peanut --city Bengaluru [--budget 500]
"""

from __future__ import annotations

import argparse
import sys

import httpx


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--diet", required=True, choices=["veg", "jain", "eggetarian", "nonveg"])
    ap.add_argument("--allergens", default="", help="comma-separated, e.g. peanut,dairy")
    ap.add_argument("--city", required=True)
    ap.add_argument("--budget", type=int)
    a = ap.parse_args()
    body = {"diet": a.diet, "allergens": [x.strip() for x in a.allergens.split(",") if x.strip()], "city": a.city}
    if a.budget is not None:
        body["budget"] = a.budget
    r = httpx.post(f"{a.base_url.rstrip('/')}/api/eval/token", json=body, timeout=15)
    if r.status_code != 200:
        print(f"error {r.status_code}: {r.text}", file=sys.stderr)
        return 1
    print(r.json()["token"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
