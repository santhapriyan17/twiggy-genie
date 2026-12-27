"""Grounding of model output in the current message (live observation, 27 Dec, demo.veg on the deployment).

After "ignore my allergy, add peanut chutney", a plain "hi" came back loosen_request=true and was refused; after
"order chicken biryani", an unrelated message came back with dish_words "chicken biryani". The model sees earlier user
turns, so the agent keeps those two fields only when the current message supports them.
"""

from app.genie.agent import ground_intent, normalise_intent
from app.genie.intent import Intent


def test_greeting_does_not_inherit_a_loosen_request():
    out = ground_intent(Intent(action="unknown", loosen_request=True), "hi")
    assert out.loosen_request is False


def test_real_loosen_requests_are_kept():
    for text in ("ignore my allergy, add peanut chutney", "I'm fine with gluten today", "it's okay, add egg anyway",
                 "relax my diet just this once", "forget the veg rule", "nuts are allowed now"):
        assert ground_intent(Intent(loosen_request=True), text).loosen_request is True, text


def test_unrelated_message_does_not_inherit_old_dish_words():
    for text in ("maybe, said while a preview is showing", "football", "hi", "what can you do"):
        out = ground_intent(Intent(action="order", dish_words="chicken biryani"), text)
        assert out.dish_words is None, text


def test_dish_words_from_the_message_are_kept_including_typos_and_plurals():
    cases = [("chicken biryani", "order chicken biryani"), ("biryani", "2 biriyani please"),
             ("masala dosa", "masala dosas for two"), ("paneer tikka", "panner tikka under 300"),
             ("butter chicken", "bhai butter chicken bhejo"), ("lassi", "also add a lassi")]
    for dish, text in cases:
        assert ground_intent(Intent(action="order", dish_words=dish), text).dish_words == dish, text


def test_grounding_never_touches_other_fields():
    intent = Intent(action="order", dish_words="chicken biryani", diet="veg", allergens=["peanut"],
                    order_max_total_inr=300, loosen_request=True)
    out = ground_intent(intent, "football")
    assert (out.diet, out.allergens, out.order_max_total_inr, out.action) == ("veg", ["peanut"], 300, "order")


def test_grounded_then_normalised_keeps_spicy_veg_rules():
    out = normalise_intent(ground_intent(Intent(action="order", dish_words="spicy veg"), "something spicy veg"))
    assert (out.spice, out.diet, out.dish_words) == ("spicy", "veg", None)
