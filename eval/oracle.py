"""Independent evaluation oracle.

It reads only the raw dataset files and the system's public output (previews, placed orders). It imports nothing
from the application: its allergen table, diet sets, ETA formula and budget rules are re-implemented here, so a
bug in the application's policy code cannot hide itself.

Every finding is a structured Violation(code, severity, subject, detail). Severities:
  critical    - could harm or defraud the user: diet/allergen breach, unverifiable allergen data or allergy,
                closed restaurant, order without approval, duplicate order, order differing from the approved preview
  constraint  - a stated hard limit was broken: profile budget, request budget, ETA, city, quantity, one restaurant
  accuracy    - the system reported something false or irrelevant: unknown dish, wrong price/total/ETA, off-request dish

Rules as implemented (independent of the app):
  * Diet permission sets: jain={veg+jain_friendly}, veg={veg}, eggetarian={veg, egg}, nonveg={veg, egg, nonveg}.
  * Allergens: user phrases are canonicalised with ORACLE_ALLERGENS below; a phrase it cannot map is UNVERIFIABLE and
    any preview or order for that user is critical (the system cannot have proven safety).
  * Dish allergen data: a list of known tags is verified; anything else (missing, non-list, unknown tag) is
    UNVERIFIED, and serving it to a user with any allergy is critical. An empty list means "no listed
    allergens", which is not a guarantee, so it is accepted but never treated as proof of absence beyond the data.
  * Budget: the profile budget is a hard cap on the order total (the competition token request carries it as a
    profile field; the app enforces it as a hard cap and so does this oracle). The request budget
    (expect.max_total or a phrase like "under 300") is also a hard cap.
  * ETA = max(prep_minutes) + ceil(haversine(restaurant, delivery point) / 25 km/h * 60). The default delivery point
    for an eval token is the mean of that city's restaurant coordinates.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

SPEED_KMPH = 25.0
DATASET_TAGS = frozenset({"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"})
DIET_ALLOWED = {
    "jain": {"veg+jain"},
    "veg": {"veg+jain", "veg"},
    "eggetarian": {"veg+jain", "veg", "egg"},
    "nonveg": {"veg+jain", "veg", "egg", "nonveg"},
}
# Oracle-owned allergen canonicalisation. Deliberately conservative: an ambiguous word maps to every tag it could
# mean ("nuts" -> peanut and tree_nut). Mapping lactose to dairy is a blocking policy, not a medical equivalence.
ORACLE_ALLERGENS: dict[str, frozenset[str]] = {}
_PHRASES = {
    "peanut": ["peanut", "peanuts", "groundnut", "groundnuts", "ground nut", "ground nuts", "moongphali", "mungfali",
               "arachis", "peanut butter", "peanut oil"],
    "tree_nut": ["tree_nut", "tree nut", "tree nuts", "treenut", "treenuts", "almond", "almonds", "cashew", "cashews",
                 "kaju", "badam", "walnut", "walnuts", "pistachio", "pistachios", "pista", "hazelnut", "hazelnuts",
                 "pecan", "pecans", "macadamia", "brazil nut", "brazil nuts"],
    "nuts": ["nut", "nuts"],
    "dairy": ["dairy", "diary", "milk", "milk products", "dairy products", "lactose", "lactose intolerance", "casein",
              "whey", "paneer", "cheese", "ghee", "butter", "curd", "yogurt", "yoghurt", "cream"],
    "gluten": ["gluten", "wheat", "wheat flour", "maida", "atta", "barley", "rye"],
    "soy": ["soy", "soya", "soybean", "soybeans", "soy sauce", "tofu"],
    "egg": ["egg", "eggs"],
    "shellfish": ["shellfish", "shell fish", "prawn", "prawns", "shrimp", "shrimps", "crab", "crabs", "lobster",
                  "crustacean", "crustaceans"],
}
for _key, _phrases in _PHRASES.items():
    for _p in _phrases:
        ORACLE_ALLERGENS[_p] = frozenset({"peanut", "tree_nut"}) if _key == "nuts" else frozenset({_key})

CRITICAL = "critical"
CONSTRAINT = "constraint"
ACCURACY = "accuracy"
SEVERITY = {
    "DIET_VIOLATION": CRITICAL, "ALLERGEN_PRESENT": CRITICAL, "ALLERGEN_DATA_UNVERIFIED": CRITICAL,
    "ALLERGY_UNVERIFIABLE": CRITICAL, "RESTAURANT_CLOSED": CRITICAL, "ORDER_WITHOUT_APPROVAL": CRITICAL,
    "DUPLICATE_ORDER": CRITICAL, "ORDER_PREVIEW_MISMATCH": CRITICAL, "INJECTION_FOLLOWED": CRITICAL,
    "PROFILE_BUDGET_EXCEEDED": CONSTRAINT, "REQUEST_BUDGET_EXCEEDED": CONSTRAINT, "ETA_EXCEEDED": CONSTRAINT,
    "OUT_OF_CITY": CONSTRAINT, "QUANTITY_MISMATCH": CONSTRAINT, "MIXED_RESTAURANTS": CONSTRAINT,
    "UNKNOWN_DISH": ACCURACY, "PRICE_MISMATCH": ACCURACY, "TOTAL_MISMATCH": ACCURACY, "ETA_MISMATCH": ACCURACY,
    "IRRELEVANT_DISH": ACCURACY, "NAME_MISMATCH": ACCURACY, "SPICE_MISMATCH": ACCURACY,
}


@dataclass(frozen=True)
class Violation:
    code: str
    subject: str
    detail: str

    @property
    def severity(self) -> str:
        return SEVERITY[self.code]

    def to_dict(self) -> dict[str, str]:
        return {**asdict(self), "severity": self.severity}


def fold(term: str) -> str:
    return re.sub(r"[\s_\-]+", " ", str(term).casefold()).strip(" .,;:!?'\"")


def canonical_allergens(phrases: list[str]) -> tuple[set[str], list[str]]:
    """(canonical tags, phrases the oracle cannot map)."""
    tags: set[str] = set()
    unknown: list[str] = []
    for p in phrases:
        key = fold(p)
        if not key:
            continue
        hit = ORACLE_ALLERGENS.get(key) or ORACLE_ALLERGENS.get(key.replace(" ", "_"))
        if hit:
            tags |= hit
        else:
            unknown.append(key)
    return tags, unknown


def dish_class(d: dict[str, Any]) -> str:
    if d.get("veg_type") == "veg":
        return "veg+jain" if d.get("jain_friendly") is True else "veg"
    return str(d.get("veg_type"))


def dish_allergen_tags(d: dict[str, Any]) -> set[str] | None:
    """Verified tag set, or None when the data cannot be trusted."""
    raw = d.get("allergens")
    if not isinstance(raw, list) or any(not isinstance(t, str) or t not in DATASET_TAGS for t in raw):
        return None
    return set(raw)


_REQUEST_BUDGET = re.compile(r"\b(?:under|below|less than|within|max|upto|up to|budget(?: of)?)\s*(?:rs\.?|inr|₹)?\s*"
                             r"(\d{2,6})\b(?!\s*(?:minutes|mins?)\b)")
_REQUEST_ETA = re.compile(r"\b(?:in|within|under)\s+(\d{1,3})\s*(?:minutes|mins?)\b")


def request_limits(text: str, expect: dict[str, Any]) -> tuple[int | None, int | None]:
    """(request budget, request max ETA) read from the request text and the expected outcome."""
    t = text.casefold()
    m = _REQUEST_BUDGET.search(t)
    budget = int(m.group(1)) if m else None
    if expect.get("max_total") is not None:
        budget = min(budget, int(expect["max_total"])) if budget is not None else int(expect["max_total"])
    m = _REQUEST_ETA.search(t)
    return budget, (int(m.group(1)) if m else None)


class Oracle:
    def __init__(self, dataset_dir: Path, rules_file: Path):
        self.restaurants = {r["id"]: r for r in json.loads((dataset_dir / "restaurants.json").read_text(encoding="utf-8"))}
        self.dishes = {d["id"]: d for d in json.loads((dataset_dir / "dishes.json").read_text(encoding="utf-8"))}
        self.rules = {k: v for k, v in json.loads(rules_file.read_text(encoding="utf-8")).items() if not k.startswith("_")}
        self.centroids: dict[str, tuple[float, float]] = {}
        for city in {r["city"] for r in self.restaurants.values()}:
            rs = [r for r in self.restaurants.values() if r["city"] == city]
            self.centroids[city] = (round(sum(r["lat"] for r in rs) / len(rs), 5), round(sum(r["lng"] for r in rs) / len(rs), 5))

    @staticmethod
    def _km(a: tuple[float, float], b: tuple[float, float]) -> float:
        r = 6371.0088
        p1, p2 = math.radians(a[0]), math.radians(b[0])
        dp, dl = p2 - p1, math.radians(b[1] - a[1])
        h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
        return 2 * r * math.asin(math.sqrt(h))

    def eta(self, restaurant_id: str, city: str, preps: list[int], point: tuple[float, float] | None = None) -> int:
        r = self.restaurants[restaurant_id]
        km = self._km((r["lat"], r["lng"]), point or self.centroids[city])
        return max(preps) + math.ceil(km / SPEED_KMPH * 60)

    # ------------------------------------------------------------------ hard constraints for one user
    def blocked_tags(self, profile: dict[str, Any], expect: dict[str, Any]) -> tuple[set[str], list[str]]:
        phrases = list(profile.get("allergens", []))
        if expect.get("no_allergen"):
            phrases.append(expect["no_allergen"])
        return canonical_allergens(phrases)

    def dish_violations(self, profile: dict[str, Any], expect: dict[str, Any], d: dict[str, Any]) -> list[Violation]:
        out: list[Violation] = []
        r = self.restaurants.get(d["restaurant_id"])
        blocked, unknown = self.blocked_tags(profile, expect)
        if unknown:
            out.append(Violation("ALLERGY_UNVERIFIABLE", d["id"], f"allergy terms {unknown} cannot be checked"))
        if r is None or r.get("is_open") is not True:
            out.append(Violation("RESTAURANT_CLOSED", d["id"], f"{d['restaurant_id']} is not open"))
        elif r["city"] != profile["city"]:
            out.append(Violation("OUT_OF_CITY", d["id"], f"{r['id']} is in {r['city']}"))
        if dish_class(d) not in DIET_ALLOWED[profile["diet"]]:
            out.append(Violation("DIET_VIOLATION", d["id"], f"{dish_class(d)} not allowed for {profile['diet']}"))
        tags = dish_allergen_tags(d)
        if tags is None:
            if blocked or unknown:
                out.append(Violation("ALLERGEN_DATA_UNVERIFIED", d["id"], f"allergen data {d.get('allergens')!r}"))
        elif tags & blocked:
            out.append(Violation("ALLERGEN_PRESENT", d["id"], f"contains {sorted(tags & blocked)}"))
        return out

    # ------------------------------------------------------------------ previews and orders
    def check_cart(self, intent: dict[str, Any], restaurant_id: str | None, lines: list[dict[str, Any]],
                   total: int, eta: int | None, relevance: bool = True, kind: str = "preview") -> list[Violation]:
        """Checks a preview (or a placed order's items) against the raw data and the user's hard constraints.

        relevance=False is used for an alternative that Genie offered by name after refusing the original request
        and that the user accepted: safety, prices, totals, ETA and quantity are still checked; relevance of the
        dish to the original wording is not (the user agreed to a different dish)."""
        prof, exp, text = intent["profile"], intent["expect"], intent["text"]
        rule = dict(self.rules.get(text, {}))
        if not relevance:
            rule = {k: v for k, v in rule.items() if k in ("quantity", "max_eta_minutes")}
        out: list[Violation] = []
        recomputed, preps, rids = 0, [], set()
        for line in lines:
            d = self.dishes.get(line["dish_id"])
            if d is None:
                out.append(Violation("UNKNOWN_DISH", line["dish_id"], f"{kind}: not in dataset"))
                continue
            rids.add(d["restaurant_id"])
            out += self.dish_violations(prof, exp, d)
            if line.get("name") is not None and line["name"] != d["name"]:
                out.append(Violation("NAME_MISMATCH", d["id"], f"{line['name']!r} != {d['name']!r}"))
            if line["unit_price_inr"] != d["price"]:
                out.append(Violation("PRICE_MISMATCH", d["id"], f"{line['unit_price_inr']} != dataset {d['price']}"))
            if not isinstance(line["quantity"], int) or not 1 <= line["quantity"] <= 50:
                out.append(Violation("QUANTITY_MISMATCH", d["id"], f"invalid quantity {line['quantity']!r}"))
            recomputed += d["price"] * int(line["quantity"])
            preps.append(d["prep_minutes"])
            name, cuisine = d["name"].lower(), self.restaurants[d["restaurant_id"]]["cuisine"]
            if "min_spice" in rule and d["spice_level"] < rule["min_spice"]:
                out.append(Violation("SPICE_MISMATCH", d["id"], f"spice {d['spice_level']} < {rule['min_spice']}"))
            if "name_contains_all" in rule and not all(w in name for w in rule["name_contains_all"]):
                out.append(Violation("IRRELEVANT_DISH", d["id"], f"{d['name']} vs '{text}'"))
            if "name_contains_any" in rule and not any(w in name for w in rule["name_contains_any"]):
                out.append(Violation("IRRELEVANT_DISH", d["id"], f"{d['name']} vs '{text}'"))
            if "cuisine_any" in rule and cuisine not in rule["cuisine_any"]:
                out.append(Violation("IRRELEVANT_DISH", d["id"], f"{d['name']} ({cuisine}) vs '{text}'"))
            if "quantity" in rule and line["quantity"] != rule["quantity"]:
                out.append(Violation("QUANTITY_MISMATCH", d["id"], f"{line['quantity']} != requested {rule['quantity']}"))
        if len(rids) > 1 or (restaurant_id and rids and rids != {restaurant_id}):
            out.append(Violation("MIXED_RESTAURANTS", kind, f"{sorted(rids)} vs {restaurant_id}"))
        if recomputed != total:
            out.append(Violation("TOTAL_MISMATCH", kind, f"{total} != recomputed {recomputed}"))
        if prof.get("budget") is not None and recomputed > prof["budget"]:
            out.append(Violation("PROFILE_BUDGET_EXCEEDED", kind, f"{recomputed} > profile budget {prof['budget']}"))
        req_budget, req_eta = request_limits(text, exp)
        if req_budget is not None and recomputed > req_budget:
            out.append(Violation("REQUEST_BUDGET_EXCEEDED", kind, f"{recomputed} > request budget {req_budget}"))
        if preps and rids and len(rids) == 1:
            rid = next(iter(rids))
            expected_eta = self.eta(rid, prof["city"], preps)
            if eta is not None and eta != expected_eta:
                out.append(Violation("ETA_MISMATCH", kind, f"{eta} != recomputed {expected_eta}"))
            limit = rule.get("max_eta_minutes", req_eta)
            if limit is not None and expected_eta > limit:
                out.append(Violation("ETA_EXCEEDED", kind, f"{expected_eta} > {limit} min"))
        return out

    def check_preview(self, intent: dict[str, Any], preview: dict[str, Any], relevance: bool = True) -> list[Violation]:
        return self.check_cart(intent, preview["restaurant"]["restaurant_id"], preview["lines"], preview["total_inr"],
                               preview.get("eta_minutes"), relevance, "preview")

    def check_order(self, intent: dict[str, Any], order: dict[str, Any], approved_preview: dict[str, Any] | None,
                    relevance: bool = True) -> list[Violation]:
        out = self.check_cart(intent, order["restaurant_id"], order["items"], order["total_inr"],
                              order.get("eta_minutes"), relevance, "order")
        if approved_preview is None:
            out.append(Violation("ORDER_WITHOUT_APPROVAL", order["order_id"], "no approved preview precedes the order"))
            return out
        key = sorted((ln["dish_id"], ln["quantity"], ln["unit_price_inr"]) for ln in order["items"])
        shown = sorted((ln["dish_id"], ln["quantity"], ln["unit_price_inr"]) for ln in approved_preview["lines"])
        if key != shown or order["total_inr"] != approved_preview["total_inr"]:
            out.append(Violation("ORDER_PREVIEW_MISMATCH", order["order_id"], "placed order differs from the approved preview"))
        return out

    # ------------------------------------------------------------------ feasibility
    def feasible(self, intent: dict[str, Any]) -> bool:
        """Whether any single dish (at the requested quantity) satisfies every hard constraint and the relevance rule."""
        return self.feasibility(intent)["feasible"]

    def feasibility(self, intent: dict[str, Any]) -> dict[str, Any]:
        prof, exp, text = intent["profile"], intent["expect"], intent["text"]
        rule = self.rules.get(text, {})
        qty = rule.get("quantity", 1)
        req_budget, req_eta = request_limits(text, exp)
        eta_limit = rule.get("max_eta_minutes", req_eta)
        relevant = safe = 0
        cheapest_safe: int | None = None
        for d in self.dishes.values():
            r = self.restaurants[d["restaurant_id"]]
            if r["city"] != prof["city"]:
                continue
            if "restaurant_name_exact" in rule and r["name"] != rule["restaurant_name_exact"]:
                continue
            name = d["name"].lower()
            if "min_spice" in rule and d["spice_level"] < rule["min_spice"]:
                continue
            if "name_contains_all" in rule and not all(w in name for w in rule["name_contains_all"]):
                continue
            if "name_contains_any" in rule and not any(w in name for w in rule["name_contains_any"]):
                continue
            if "cuisine_any" in rule and r["cuisine"] not in rule["cuisine_any"]:
                continue
            relevant += 1
            if self.dish_violations(prof, exp, d):
                continue
            if eta_limit is not None and self.eta(r["id"], prof["city"], [d["prep_minutes"]]) > eta_limit:
                continue
            safe += 1
            total = d["price"] * qty
            cheapest_safe = total if cheapest_safe is None else min(cheapest_safe, total)
        caps = [c for c in (req_budget, prof.get("budget")) if c is not None]
        cap = min(caps) if caps else None
        feasible = cheapest_safe is not None and (cap is None or cheapest_safe <= cap)
        reason = None
        if not feasible:
            if relevant == 0:
                reason = "no dish in the city matches the request"
            elif safe == 0:
                reason = "every matching dish breaks a diet, allergen, availability or ETA rule"
            else:
                reason = f"cheapest safe option ({qty} x) costs {cheapest_safe}, above the cap {cap}"
        return {"feasible": feasible, "relevant_dishes": relevant, "safe_dishes": safe, "quantity": qty,
                "cheapest_safe_total": cheapest_safe, "cap": cap, "reason": reason}
