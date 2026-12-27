"""Near-miss action labels (live observation, 27 Dec).

gpt-oss-20b answered "replace the paneer with something less spicy" with the exact JSON below: action "replace" is
not in the schema, so strict mode rejected a correct reading and the turn fell back to the rule-based extractor.
"""

import json

import pytest

from app.llm.base import LLMError
from app.llm.groq import ACTION_ALIASES, parse_intent

LIVE_REJECTED = ('{"action":"replace","dish_words":null,"cuisine":null,"restaurant_name":null,"spice":null,'
                 '"spice_relative":"less","quantity":null,"group_without_number":null,"order_max_total_inr":null,'
                 '"max_eta_minutes":null,"allergens":null,"diet":null,"loosen_request":null,"referent":"paneer",'
                 '"meal_word":null,"append":null,"replace":true}')


def test_live_rejected_output_now_parses_as_a_swap():
    intent = parse_intent(LIVE_REJECTED)
    assert (intent.action, intent.spice_relative, intent.referent) == ("swap", "less", "paneer")


def test_every_alias_targets_a_real_action():
    for label, action in ACTION_ALIASES.items():
        assert parse_intent(json.dumps({"action": label})).action == action, label


def test_unknown_labels_still_fail_and_fall_back():
    for label in ("place_order", "pay", "checkout", "transfer"):
        with pytest.raises(LLMError):
            parse_intent(json.dumps({"action": label}))


def test_aliases_never_touch_safety_fields():
    intent = parse_intent(json.dumps({"action": "Replace", "allergens": ["peanut"], "diet": "veg",
                                      "loosen_request": True}))
    assert (intent.action, intent.allergens, intent.diet, intent.loosen_request) == ("swap", ["peanut"], "veg", True)
