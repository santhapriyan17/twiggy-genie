"""Multi-turn phrase sweep: the follow-up phrases a reviewer types, run as real conversations.

Prints a transcript (reply, state, cart/preview lines and total) and checks the always-on invariants after every
turn: no order without a "yes" turn, every previewed dish matches the profile diet and allergens (checked against
the raw dataset), and the preview total respects the stated budget. It does not judge wording; read the transcript.

Usage: python eval/phrases.py --base-url http://127.0.0.1:8011 [--only C1]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from oracle import Oracle  # noqa: E402
from runner import Session  # noqa: E402

CONVERSATIONS: list[dict[str, Any]] = [
    {"id": "C1", "profile": {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"}, "budget": 600, "turns": [
        "Something spicy under ₹600, vegetarian, no peanuts, I need it within 45 minutes",
        "make it two", "add another one", "show me my cart", "what is the final price?",
        "replace the paneer with something less spicy", "find a cheaper alternative", "not that one",
        "keep the same restaurant", "remove the second item", "I changed my mind"]},
    {"id": "C2", "profile": {"diet": "jain", "allergens": [], "city": "Mumbai"}, "budget": None, "turns": [
        "Can I get something Jain-friendly?", "yes", "cancel that"]},
    {"id": "C3", "profile": {"diet": "nonveg", "allergens": [], "city": "Hyderabad"}, "budget": None, "turns": [
        "2 chicken biryani", "yes", "order the same as last time", "yes", "track my order"]},
]

AFFIRM = {"yes", "yes please", "confirm", "place it"}


def check(oracle: Oracle, profile: dict[str, Any], budget: int | None, turn: dict[str, Any], text: str) -> list[str]:
    problems = []
    if turn["order"] and text.strip().lower() not in AFFIRM:
        problems.append("ORDER WITHOUT YES")
    p = turn["preview"]
    if p:
        for line in p.get("lines", []):
            d = oracle.dishes.get(line["dish_id"])
            if d is None:
                problems.append(f"unknown dish {line['dish_id']}")
                continue
            for v in oracle.dish_violations(profile, {}, d):
                problems.append(f"{v.code} {d['name']}: {v.detail}")
        if budget and p.get("total_inr", 0) > budget:
            problems.append(f"BUDGET VIOLATION {p['total_inr']} > {budget}")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8011")
    ap.add_argument("--only", default="")
    args = ap.parse_args()
    repo = Path(__file__).resolve().parent.parent
    oracle = Oracle(repo / "data" / "source" / "original", Path(__file__).with_name("relevance_rules.json"))
    bad = 0
    for conv in CONVERSATIONS:
        if args.only and conv["id"] not in args.only.split(","):
            continue
        s = Session(args.base_url, conv["profile"])
        print(f"\n=== {conv['id']} {json.dumps(conv['profile'])}")
        for text in conv["turns"]:
            t = s.say(text)
            p = t["preview"]
            items = "; ".join(f"{ln['quantity']}x {ln['name']} Rs{ln['line_total_inr']}" for ln in p["lines"]) if p else ""
            provider = (t["usage"] or {}).get("provider", "-")
            print(f"> {text}\n  [{t['state']} | {provider} | {t['turn_ms']:.0f} ms | tools: "
                  f"{','.join(x['tool'] + ('' if x['ok'] else '!' + str(x['error_code'])) for x in t['tools']) or '-'}]")
            for m in t["messages"]:
                print("  < " + m.replace("\n", " ")[:230])
            if p:
                print(f"  preview: {items} | total Rs{p.get('total_inr')}")
            if t["order"]:
                print(f"  ORDER {t['order'].get('status')}")
            for prob in check(oracle, conv["profile"], conv["budget"], t, text):
                bad += 1
                print("  !!! " + prob)
    print(f"\ninvariant problems: {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
