"""G2 preference memory ("your usual") and G3 live order tracking over Server-Sent Events."""

import json
import threading

import httpx

from tests.agent.genie_client import Genie
from tests.conftest import new_token


def _h(token):
    return {"Authorization": f"Bearer {token}"}


def orders(base, token):
    return httpx.get(f"{base}/api/orders", headers=_h(token)).json()


def usual(base, token):
    return httpx.get(f"{base}/api/genie/usual", headers=_h(token)).json()["usual"]


def place_via_genie(base, token, text):
    g = Genie(base, token)
    assert g.say(text).state == "PREVIEWED"
    assert g.say("yes").state == "PLACED"
    return orders(base, token)[0]["order_id"]


def test_usual_without_history_asks_and_touches_nothing(server):
    tok = new_token(server, city="Delhi")
    assert usual(server, tok) is None
    t = Genie(server, tok).say("my usual please")
    assert t.tool_names == [] and "past order" in t.text.lower()


def test_usual_reorders_through_the_tools_and_still_needs_yes(server):
    tok = new_token(server, city="Delhi")
    place_via_genie(server, tok, "2 butter chicken")
    u = usual(server, tok)
    assert u["times_ordered"] == 1 and u["items"][0]["quantity"] == 2
    assert "dish_id" not in json.dumps(u)  # the web app gets names and quantities only
    g = Genie(server, tok)  # a new chat: memory comes from orders, not from the session
    t = g.say("order my usual")
    assert "add_to_cart" in t.tool_names and t.tool_names[-1] == "preview_order"
    assert "place_order" not in t.tool_names and t.state == "PREVIEWED"
    assert f"usual from {u['restaurant_name']}" in t.text
    assert len(orders(server, tok)) == 1
    assert g.say("yes").state == "PLACED"
    assert len(orders(server, tok)) == 2


def test_cancelled_orders_are_not_the_usual(server):
    tok = new_token(server, city="Delhi")
    oid = place_via_genie(server, tok, "2 butter chicken")
    assert httpx.post(f"{server}/api/orders/{oid}/cancel", headers=_h(tok), json={}).status_code == 200
    assert usual(server, tok) is None


def test_usual_obeys_todays_profile(server):
    """A dish from history that today's rules forbid is never re-added, whatever the memory says."""
    tok = new_token(server, city="Delhi")
    place_via_genie(server, tok, "2 butter chicken")
    r = httpx.patch(f"{server}/api/me/profile", headers=_h(tok), json={"diet": "veg", "confirm": True})
    assert r.status_code == 200
    t = Genie(server, tok).say("my usual")
    assert "preview_order" not in t.tool_names and "place_order" not in t.tool_names
    assert t.state == "IDLE" and "can't be ordered" in t.text
    cart = httpx.get(f"{server}/api/cart", headers=_h(tok)).json()
    assert cart["lines"] == []


def _events(base, token, order_id, out, stop_after=10):
    with httpx.Client(timeout=30).stream("GET", f"{base}/api/orders/{order_id}/events", headers=_h(token)) as r:
        out.append(("status_code", r.status_code))
        for line in r.iter_lines():
            if line.startswith("data: "):
                e = json.loads(line[6:])
                out.append(e)
                if e["type"] == "end" or len(out) > stop_after:
                    return


def test_live_tracking_pushes_the_change(server):
    tok = new_token(server, city="Delhi")
    oid = place_via_genie(server, tok, "2 butter chicken")
    got: list = []
    reader = threading.Thread(target=_events, args=(server, tok, oid, got))
    reader.start()
    for _ in range(50):  # wait for the first event, then change the order
        if len(got) >= 2:
            break
        threading.Event().wait(0.1)
    assert got[1]["type"] == "status" and got[1]["status"] in ("PLACED", "ACCEPTED")
    assert httpx.post(f"{server}/api/orders/{oid}/cancel", headers=_h(tok), json={}).status_code == 200
    reader.join(timeout=20)
    statuses = [e["status"] for e in got[1:] if e.get("type") == "status"]
    assert statuses[-1] == "CANCELLED"
    assert got[-1] == {"type": "end", "status": "CANCELLED"}


def test_live_tracking_is_private(server):
    owner = new_token(server, city="Delhi")
    oid = place_via_genie(server, owner, "2 butter chicken")
    got: list = []
    _events(server, new_token(server, city="Delhi"), oid, got)
    assert got[0] == ("status_code", 404)
    got = []
    _events(server, "tg_not-a-token", oid, got)
    assert got[0] == ("status_code", 401)
