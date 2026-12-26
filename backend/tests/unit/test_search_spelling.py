"""Spelling fallback for search queries (used only when a query matches no dish)."""

from types import SimpleNamespace

from app.search.service import correct_tokens

DISHES = [SimpleNamespace(base_name=n) for n in
          ("Veg Dum Biryani", "Hyderabadi Chicken Biryani", "Masala Dosa", "Paneer Butter Masala", "Gulab Jamun")]


def test_misspellings_map_to_dish_words():
    assert correct_tokens(["biriyani"], DISHES) == {"biriyani": "biryani"}
    assert correct_tokens(["panner", "masla"], DISHES) == {"panner": "paneer", "masla": "masala"}


def test_known_and_unrelated_words_are_left_alone():
    assert correct_tokens(["dosa", "dosas"], DISHES) == {}       # known (and plural)
    assert correct_tokens(["sushi"], DISHES) == {}               # nothing close: never widened to other dishes
    assert correct_tokens(["dum"], DISHES) == {}                 # short tokens are not corrected
