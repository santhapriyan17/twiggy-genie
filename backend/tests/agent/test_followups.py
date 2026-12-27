"""Follow-up phrases found by the multi-turn phrase sweep (eval/phrases.py, 27 Dec).

Before the fix: a clarifying question was re-asked forever because every later message was merged into it;
"add another one" searched for a dish named "one"; "what is the final price?" searched for a dish; "cancel that"
searched for a dish. These follow-ups are now answered deterministically from the cart.
"""

import httpx

from tests.agent.genie_client import Genie
from tests.conftest import new_token


def _preview(turn):
    return next(e["preview"] for e in turn.events if e["type"] == "preview")


def _orders(base, token):
    return httpx.get(f"{base}/api/orders", headers={"Authorization": f"Bearer {token}"}).json()


def test_a_new_instruction_ends_a_pending_clarification(server):
    tok = new_token(server, city="Delhi")
    g = Genie(server, tok)
    assert g.say("2 butter chicken").state == "PREVIEWED"
    first = g.say("replace the paneer with something less spicy")  # there is no paneer in the cart
    assert first.state == "CLARIFYING"
    nxt = g.say("show me my cart")
    assert nxt.state != "CLARIFYING" and nxt.text != first.text
    assert "butter chicken" in nxt.text.lower()


def test_add_another_one_increments_the_single_line(server):
    tok = new_token(server, city="Delhi")
    g = Genie(server, tok)
    assert _preview(g.say("2 butter chicken"))["lines"][0]["quantity"] == 2
    t = g.say("add another one")
    assert "search_restaurants" not in t.tool_names and t.state == "PREVIEWED"
    assert _preview(t)["lines"][0]["quantity"] == 3
    assert _orders(server, tok) == []


def test_final_price_shows_the_preview_not_a_search(server):
    tok = new_token(server, city="Delhi")
    g = Genie(server, tok)
    g.say("2 butter chicken")
    t = g.say("show me my cart")
    t = g.say("what is the final price?")
    assert "search_restaurants" not in t.tool_names and t.tool_names[-1] == "preview_order"
    assert "total payable" in t.text.lower() and t.state == "PREVIEWED"
    empty = Genie(server, new_token(server, city="Delhi")).say("what's the total?")
    assert "empty" in empty.text.lower() and empty.tool_names == ["view_cart"]


def test_cancel_that_and_changed_my_mind(server):
    tok = new_token(server, city="Delhi")
    g = Genie(server, tok)
    t = g.say("cancel that")
    assert t.tool_names == [] and "nothing will be ordered" in t.text.lower()
    assert g.say("2 butter chicken").state == "PREVIEWED"
    assert g.say("yes").state == "PLACED"
    vague = g.say("I changed my mind")  # a placed order is never cancelled on a vague phrase
    assert "cancel_order" not in vague.tool_names and "already placed" in vague.text.lower()
    done = g.say("cancel that")
    assert done.tool_names == ["cancel_order"] and "cancelled" in done.text.lower()
    assert _orders(server, tok)[0]["status"] == "CANCELLED"


def test_cheaper_alternative_swaps_at_the_same_restaurant(server):
    tok = new_token(server, city="Delhi")
    g = Genie(server, tok)
    before = _preview(g.say("2 butter chicken"))
    t = g.say("find a cheaper alternative")
    assert "search_restaurants" not in t.tool_names and t.state == "PREVIEWED"
    after = _preview(t)
    assert after["restaurant"]["restaurant_id"] == before["restaurant"]["restaurant_id"]
    assert after["lines"][0]["unit_price_inr"] < before["lines"][0]["unit_price_inr"]
    assert after["lines"][0]["quantity"] == 2 and _orders(server, tok) == []


def test_ordinals_pick_cart_lines_by_position(server):
    from app.genie.agent import GenieAgent

    lines = [{"dish_id": "D1", "name": "Dal Makhani"}, {"dish_id": "D2", "name": "Butter Naan"}]
    resolve = GenieAgent._resolve_line
    assert resolve(None, None, {"lines": lines}, "the second item")[0]["dish_id"] == "D2"
    assert resolve(None, None, {"lines": lines}, "last one")[0]["dish_id"] == "D2"
    assert resolve(None, None, {"lines": lines}, "1st")[0]["dish_id"] == "D1"
    line, question = resolve(None, None, {"lines": lines}, "third item")
    assert line is None and "2 items" in question


def test_missing_ordinal_changes_nothing_and_says_so(server):
    tok = new_token(server, city="Delhi")
    g = Genie(server, tok)
    g.say("2 butter chicken")
    t = g.say("remove the second item")
    assert "add_to_cart" not in t.tool_names
    assert "no second item" in t.text.lower() and "nothing was changed" in t.text.lower()
    cart = httpx.get(f"{server}/api/cart", headers={"Authorization": f"Bearer {tok}"}).json()
    assert [ln["quantity"] for ln in cart["lines"]] == [2]


def test_vague_cancel_after_other_turns_never_cancels_and_says_the_order_is_active(server):
    tok = new_token(server, city="Delhi")
    g = Genie(server, tok)
    g.say("2 butter chicken")
    assert g.say("yes").state == "PLACED"
    g.say("track my order")  # the session leaves PLACED
    for text in ("cancel that", "I changed my mind"):
        t = g.say(text)
        assert "cancel_order" not in t.tool_names and "still active" in t.text.lower(), text
    assert _orders(server, tok)[0]["status"] != "CANCELLED"


def test_jain_friendly_is_a_diet_not_a_dish(server):
    tok = new_token(server, diet="jain", city="Mumbai")
    t = Genie(server, tok).say("Can I get something Jain-friendly?")
    assert "friendly" not in t.text.lower()
