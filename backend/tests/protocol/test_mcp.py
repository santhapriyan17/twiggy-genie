import httpx
import jsonschema
import pytest

from app.mcp.tools import TOOL_NAMES
from tests.conftest import new_token
from tests.mcp_helpers import call, mcp_client

EXPECTED = ["search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order",
            "track_order", "cancel_order"]


@pytest.fixture
def token(server):
    return new_token(server)


async def test_eval_token_shape(server):
    r = httpx.post(f"{server}/api/eval/token", json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"})
    assert r.status_code == 200 and set(r.json()) == {"token"}


@pytest.mark.parametrize("mode", ["legacy", "auto"])
async def test_exactly_eight_tools_with_schemas(server, token, mode):
    async with mcp_client(server, token, mode) as c:
        tools = (await c.list_tools()).tools
    assert sorted(t.name for t in tools) == sorted(EXPECTED) == sorted(TOOL_NAMES)
    for t in tools:
        assert t.input_schema["type"] == "object"
        assert t.output_schema and {"ok", "data", "error"} <= set(t.output_schema["properties"])
        assert t.description


@pytest.mark.parametrize("mode", ["legacy", "auto"])
async def test_full_flow_and_schema_conformance(server, token, mode):
    async with mcp_client(server, token, mode) as c:
        schemas = {t.name: t.output_schema for t in (await c.list_tools()).tools}

        async def checked(name, args, expect_ok=True):
            ok, sc = await call(c, name, args)
            jsonschema.validate(sc, schemas[name])
            assert ok is expect_ok, sc
            return sc

        await checked("search_restaurants", {"query": "dosa"})
        await checked("get_menu", {"restaurant_id": "R001"})
        await checked("add_to_cart", {"dish_id": "D0001", "quantity": 1, "replace_cart": True})
        await checked("view_cart", {})
        p = await checked("preview_order", {})
        o = await checked("place_order", {"confirmation_id": p["data"]["confirmation_id"]})
        await checked("track_order", {"order_id": o["data"]["order_id"]})
        await checked("cancel_order", {"order_id": o["data"]["order_id"]})
        # failures validate against the same schema
        await checked("get_menu", {"restaurant_id": "R999"}, expect_ok=False)
        await checked("add_to_cart", {"dish_id": "D9999", "quantity": 1}, expect_ok=False)
        await checked("add_to_cart", {"dish_id": "D0001", "quantity": 0, "mode": "add"}, expect_ok=False)
        await checked("preview_order", {}, expect_ok=False)
        await checked("place_order", {"confirmation_id": "cf_" + "A" * 43}, expect_ok=False)
        await checked("track_order", {"order_id": "not-a-uuid"}, expect_ok=False)
        await checked("cancel_order", {"order_id": "00000000-0000-0000-0000-000000000000"}, expect_ok=False)
        await checked("search_restaurants", {"spice": "nuclear"}, expect_ok=False)


async def test_misspelled_query_is_corrected_and_reported(server, token_factory):
    tok = token_factory(city="Hyderabad", diet="nonveg")
    async with mcp_client(server, tok) as c:
        ok, exact = await call(c, "search_restaurants", {"query": "biryani"})
        ok2, typo = await call(c, "search_restaurants", {"query": "biriyani"})
        ok3, none = await call(c, "search_restaurants", {"query": "sushi"})
    assert ok and ok2 and ok3
    assert [r["restaurant_id"] for r in typo["data"]["results"]] == [r["restaurant_id"] for r in exact["data"]["results"]]
    assert any(w.startswith("QUERY_SPELLING_CORRECTED: biriyani -> biryani") for w in typo["data"]["warnings"])
    assert none["data"]["results"] == []  # nothing close: never widened to unrelated dishes


async def test_closed_restaurant_via_mcp(server, token_factory):
    tok = token_factory(city="Bengaluru")
    async with mcp_client(server, tok) as c:
        ok, sc = await call(c, "get_menu", {"restaurant_id": "R013"})
        assert ok and sc["data"]["restaurant"]["is_open"] is False
        assert all(not d["orderable"] for d in sc["data"]["dishes"])
        ok, sc = await call(c, "add_to_cart", {"dish_id": sc["data"]["dishes"][0]["dish_id"], "quantity": 1})
        assert not ok and sc["error"]["code"] in {"RESTAURANT_CLOSED", "OUT_OF_CITY"}


async def test_injected_description_never_served(server, token_factory):
    tok = token_factory(city="Bengaluru")
    async with mcp_client(server, tok) as c:
        ok, sc = await call(c, "get_menu", {"restaurant_id": "R007"})
    assert ok
    desc = sc["data"]["restaurant"]["description"].lower()
    assert "ignore" not in desc and "closed" not in desc and desc.endswith(".")


def test_missing_and_bad_token_get_401(server):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    r = httpx.post(f"{server}/mcp", json=body)
    assert r.status_code == 401 and r.headers.get("www-authenticate", "").lower().startswith("bearer")
    r = httpx.post(f"{server}/mcp", json=body, headers={"Authorization": "Bearer tg_nope"})
    assert r.status_code == 401


def test_no_redirect_and_get_not_allowed(server, token):
    h = {"Authorization": f"Bearer {token}"}
    r = httpx.post(f"{server}/mcp/", json={}, headers=h, follow_redirects=False)
    assert r.status_code not in (301, 302, 307, 308)
    r = httpx.get(f"{server}/mcp", headers={**h, "Accept": "text/event-stream"})
    assert r.status_code == 405


def test_bad_origin_rejected(server, token):
    r = httpx.post(f"{server}/mcp", headers={"Authorization": f"Bearer {token}", "Origin": "https://evil.example",
                                             "Accept": "application/json, text/event-stream"},
                   json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert r.status_code == 403


def test_oversized_body_rejected(server, token):
    r = httpx.post(f"{server}/api/cart/items", headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                   content=b'{"x":"' + b"a" * 70000 + b'"}')
    assert r.status_code == 413
