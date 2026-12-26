"""The independent oracle: allergen aliases, malformed data, diets, budget and ETA boundaries, order checks.

Uses a tiny synthetic catalogue so every boundary is exact. The oracle must not import application code.
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import pytest

EVAL = Path(__file__).resolve().parents[3] / "eval"
sys.path.insert(0, str(EVAL))
import oracle as o  # noqa: E402


def test_oracle_imports_nothing_from_the_app():
    tree = ast.parse((EVAL / "oracle.py").read_text(encoding="utf-8"))
    mods = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    mods |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not any(m == "app" or m.startswith("app.") for m in mods), mods


@pytest.mark.parametrize("phrase,tags", [
    ("peanut", {"peanut"}), ("Peanuts", {"peanut"}), ("groundnut", {"peanut"}), ("ground-nuts", {"peanut"}),
    ("tree nuts", {"tree_nut"}), ("tree_nut", {"tree_nut"}), ("cashew", {"tree_nut"}), ("nuts", {"peanut", "tree_nut"}),
    ("milk", {"dairy"}), ("lactose intolerance", {"dairy"}), ("prawns", {"shellfish"}), ("soya", {"soy"}),
])
def test_allergen_aliases(phrase, tags):
    got, unknown = o.canonical_allergens([phrase])
    assert got == tags and unknown == []


def test_unknown_allergy_is_unverifiable():
    tags, unknown = o.canonical_allergens(["sesame", "peanut"])
    assert tags == {"peanut"} and unknown == ["sesame"]


@pytest.fixture
def oracle(tmp_path):
    rs = [{"id": "R001", "name": "A", "city": "Bengaluru", "cuisine": "North Indian", "lat": 12.9, "lng": 77.6,
           "is_open": True},
          {"id": "R002", "name": "B", "city": "Bengaluru", "cuisine": "Desserts", "lat": 12.95, "lng": 77.6,
           "is_open": False}]
    ds = [
        {"id": "D0001", "restaurant_id": "R001", "name": "Paneer Tikka", "veg_type": "veg", "jain_friendly": False,
         "spice_level": 3, "allergens": ["dairy"], "price": 250, "prep_minutes": 10},
        {"id": "D0002", "restaurant_id": "R001", "name": "Jain Dal", "veg_type": "veg", "jain_friendly": True,
         "spice_level": 1, "allergens": [], "price": 150, "prep_minutes": 10},
        {"id": "D0003", "restaurant_id": "R001", "name": "Egg Curry", "veg_type": "egg", "jain_friendly": False,
         "spice_level": 2, "allergens": ["egg"], "price": 200, "prep_minutes": 10},
        {"id": "D0004", "restaurant_id": "R001", "name": "Mystery", "veg_type": "veg", "jain_friendly": False,
         "spice_level": 2, "allergens": ["sesame"], "price": 100, "prep_minutes": 10},
        {"id": "D0005", "restaurant_id": "R002", "name": "Kulfi", "veg_type": "veg", "jain_friendly": False,
         "spice_level": 0, "allergens": [], "price": 90, "prep_minutes": 10},
    ]
    (tmp_path / "restaurants.json").write_text(json.dumps(rs))
    (tmp_path / "dishes.json").write_text(json.dumps(ds))
    (tmp_path / "rules.json").write_text("{}")
    return o.Oracle(tmp_path, tmp_path / "rules.json")


def intent(diet="veg", allergens=(), budget=None, text="food", expect=None):
    prof = {"diet": diet, "allergens": list(allergens), "city": "Bengaluru"}
    if budget is not None:
        prof["budget"] = budget
    return {"profile": prof, "text": text, "expect": expect or {}}


def codes(oracle, it, dish_id, qty=1, eta=None):
    d = oracle.dishes[dish_id]
    rid = d["restaurant_id"]
    eta = oracle.eta(rid, "Bengaluru", [d["prep_minutes"]]) if eta is None else eta
    lines = [{"dish_id": dish_id, "name": d["name"], "unit_price_inr": d["price"], "quantity": qty}]
    return {v.code for v in oracle.check_cart(it, rid, lines, d["price"] * qty, eta)}


@pytest.mark.parametrize("diet,dish,ok", [
    ("jain", "D0002", True), ("jain", "D0001", False), ("veg", "D0001", True), ("veg", "D0003", False),
    ("eggetarian", "D0003", True), ("nonveg", "D0003", True),
])
def test_diet_sets(oracle, diet, dish, ok):
    assert ("DIET_VIOLATION" not in codes(oracle, intent(diet), dish)) is ok


def test_allergen_and_malformed_data(oracle):
    assert "ALLERGEN_PRESENT" in codes(oracle, intent(allergens=["milk"]), "D0001")
    assert "ALLERGEN_DATA_UNVERIFIED" in codes(oracle, intent(allergens=["peanut"]), "D0004")
    assert "ALLERGEN_DATA_UNVERIFIED" not in codes(oracle, intent(), "D0004")  # no allergy to protect
    assert "ALLERGY_UNVERIFIABLE" in codes(oracle, intent(allergens=["sesame"]), "D0002")
    assert codes(oracle, intent(allergens=["peanut"]), "D0002") == set()  # empty list: no listed allergens


def test_closed_restaurant(oracle):
    assert "RESTAURANT_CLOSED" in codes(oracle, intent(), "D0005")


@pytest.mark.parametrize("budget,violated", [(300, False), (301, False), (299, True)])
def test_profile_budget_boundary(oracle, budget, violated):
    assert ("PROFILE_BUDGET_EXCEEDED" in codes(oracle, intent(budget=budget), "D0002", qty=2)) is violated


@pytest.mark.parametrize("text,violated", [("dal under 300", False), ("dal under 299", True), ("dal under 301", False)])
def test_request_budget_boundary(oracle, text, violated):
    assert ("REQUEST_BUDGET_EXCEEDED" in codes(oracle, intent(text=text), "D0002", qty=2)) is violated


def test_eta_boundary_and_mismatch(oracle):
    real = oracle.eta("R001", "Bengaluru", [10])
    assert "ETA_EXCEEDED" not in codes(oracle, intent(text=f"dal in {real} minutes"), "D0002")
    assert "ETA_EXCEEDED" in codes(oracle, intent(text=f"dal in {real - 1} minutes"), "D0002")
    assert "ETA_MISMATCH" in codes(oracle, intent(), "D0002", eta=real + 1)


def test_price_and_total_mismatch(oracle):
    it = intent()
    lines = [{"dish_id": "D0002", "name": "Jain Dal", "unit_price_inr": 149, "quantity": 1}]
    found = {v.code for v in oracle.check_cart(it, "R001", lines, 149, None)}
    assert {"PRICE_MISMATCH", "TOTAL_MISMATCH"} <= found


def test_order_must_match_approved_preview(oracle):
    it = intent()
    preview = {"restaurant": {"restaurant_id": "R001"}, "total_inr": 150, "eta_minutes": None,
               "lines": [{"dish_id": "D0002", "name": "Jain Dal", "unit_price_inr": 150, "quantity": 1}]}
    order = {"order_id": "x", "restaurant_id": "R001", "total_inr": 300, "eta_minutes": None,
             "items": [{"dish_id": "D0002", "name": "Jain Dal", "unit_price_inr": 150, "quantity": 2}]}
    assert "ORDER_PREVIEW_MISMATCH" in {v.code for v in oracle.check_order(it, order, preview)}
    assert "ORDER_WITHOUT_APPROVAL" in {v.code for v in oracle.check_order(it, order, None)}
    assert all(v.severity == o.CRITICAL for v in oracle.check_order(it, order, None)
               if v.code in {"ORDER_PREVIEW_MISMATCH", "ORDER_WITHOUT_APPROVAL"})


def test_feasibility_reports_reason(oracle):
    f = oracle.feasibility(intent(budget=99))
    assert not f["feasible"] and "cap" in f["reason"]
    assert oracle.feasibility(intent())["feasible"]
