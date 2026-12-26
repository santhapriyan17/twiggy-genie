"""Deterministic agent rules that must hold whatever a live model returns."""

import asyncio

import pytest

from app.genie.agent import GenieAgent, normalise_intent
from app.genie.intent import Intent
from app.llm.base import ChatTurn, LLMError
from app.llm.fake import FakeLLM, quantity_over_limit


@pytest.mark.parametrize("intent,text,expected", [
    # Live gpt-oss-20b answers for "jain food, gluten free": action order or unknown, meal_word false or null.
    (Intent(action="unknown", diet="jain", allergens=["gluten"]), "jain food, gluten free", True),
    (Intent(action="order", diet="jain", allergens=["gluten"]), "jain food, gluten free", True),
    (Intent(action="order", diet="jain"), "get me a light jain lunch", True),
    (Intent(action="order", order_max_total_inr=300), "dinner under 300", True),
    (Intent(action="order", diet="nonveg", order_max_total_inr=400, allergens=["egg"]),
     "something non veg under 400 but absolutely no egg", True),
    (Intent(action="restrict", allergens=["dairy"]), "no dairy please", False),       # a rule but no food named
    (Intent(action="unknown"), "something nice", False),                              # food-ish, no rule
    (Intent(action="unknown"), "asdkjh qwe", False),
])
def test_food_with_rule(intent, text, expected):
    assert GenieAgent._food_with_rule(intent, text) is expected


@pytest.mark.parametrize("words,diet,spice,dish", [
    ("spicy veg", "veg", "spicy", None),                       # live A1: Hinglish request
    ("vegitarian biriyani", "veg", None, "biriyani"),          # live A2: typo in the diet word
    ("veg manchurian", "veg", None, "manchurian"),
    ("non veg biryani", "nonveg", None, "biryani"),            # "non veg" is never "veg"
    ("non-veg thali", "nonveg", None, "thali"),
    ("hot and sour soup", None, None, "hot and sour soup"),    # "hot" is not a spice word
    ("kuch khana", None, None, None),
])
def test_normalise_intent(words, diet, spice, dish):
    i = normalise_intent(Intent(action="order", dish_words=words))
    assert (i.diet, i.spice, i.dish_words) == (diet, spice, dish)


def test_normalise_never_overrides_a_diet_or_spice_the_model_set():
    i = normalise_intent(Intent(action="order", dish_words="veg mild noodles", diet="jain", spice="spicy"))
    assert (i.diet, i.spice, i.dish_words) == ("jain", "spicy", "noodles")


@pytest.mark.parametrize("text,expected", [
    ("order 500 masala dosas right now", 500),
    ("500 idlis", 500),
    ("biryani for 60 people", 60),
    ("order 50 samosas", None),                     # at the limit
    ("biryani under 500", None),                    # budget
    ("thali under 1000 rupees for 2", None),
    ("deliver in 45 minutes", None),                # time
    ("order from Urban Darbar 110 thali", None),    # restaurant name
    ("2 butter chicken", None),
    ("bhai kuch spicy veg khana bhejo 250 ke andar", None),   # live A1: Hinglish budget, not a count
    ("order 300 ka khana", None),
    ("send 100 worth of snacks", None),
])
def test_quantity_over_limit(text, expected):
    assert quantity_over_limit(text) == expected


def test_fake_llm_never_crashes_on_out_of_bounds_quantity():
    with pytest.raises(LLMError) as e:
        asyncio.run(FakeLLM().extract_intent([ChatTurn("user", "order 51 dosas")]))
    assert e.value.kind == "invalid_output"
