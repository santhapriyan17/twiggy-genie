import uuid

import httpx
import pytest
from sqlalchemy import create_engine, text

from tests.conftest import ADMIN_TOKEN, new_token


def H(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/me/profile"), ("GET", "/api/restaurants"), ("GET", "/api/restaurants/R001/menu"), ("GET", "/api/cart"),
    ("POST", "/api/cart/items"), ("DELETE", "/api/cart"), ("POST", "/api/orders/preview"), ("POST", "/api/orders"),
    ("GET", "/api/orders"), ("POST", "/api/genie/sessions"),
])
def test_rest_requires_auth(server, method, path):
    assert httpx.request(method, server + path, json={}).status_code == 401


def test_admin_requires_admin_token(server):
    tok = new_token(server)
    for headers in ({}, H(tok), {"X-Admin-Token": "wrong"}):
        r = httpx.post(f"{server}/api/admin/restaurants/R001", json={"is_open": False}, headers=headers)
        assert r.status_code in (401, 403)
    r = httpx.post(f"{server}/api/admin/restaurants/R001", json={"is_open": True}, headers={"X-Admin-Token": ADMIN_TOKEN})
    assert r.status_code == 200


def test_tokens_and_passwords_are_stored_hashed(server, database):
    email = f"u{uuid.uuid4().hex[:8]}@example.test"
    password = "correct horse battery staple 42"
    r = httpx.post(f"{server}/api/auth/signup", json={"email": email, "password": password, "diet": "veg",
                                                      "allergens": [], "city": "Pune"})
    assert r.status_code == 200
    tok = r.json()["token"]
    eng = create_engine(database)
    with eng.connect() as c:
        dump = " ".join(str(v) for row in c.execute(text("SELECT * FROM auth_tokens")).all() for v in row)
        dump += " ".join(str(v) for row in c.execute(text("SELECT * FROM users")).all() for v in row)
    eng.dispose()
    assert tok not in dump and password not in dump
    assert httpx.post(f"{server}/api/auth/login", json={"email": email, "password": "wrong"}).status_code == 401
    assert httpx.post(f"{server}/api/auth/login", json={"email": email, "password": password}).status_code == 200


def test_profile_change_requires_explicit_confirm(server):
    tok = new_token(server)
    r = httpx.patch(f"{server}/api/me/profile", headers=H(tok), json={"allergens": []})
    assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_REQUEST"
    r = httpx.patch(f"{server}/api/me/profile", headers=H(tok), json={"allergens": ["peanut"], "confirm": True})
    assert r.status_code == 200 and "peanut" in r.json()["allergens"]


def test_cross_user_order_access_denied(server):
    a, b = new_token(server), new_token(server)
    httpx.post(f"{server}/api/cart/items", headers=H(a), json={"dish_id": "D0001", "quantity": 1, "replace_cart": True})
    p = httpx.post(f"{server}/api/orders/preview", headers=H(a), json={}).json()
    o = httpx.post(f"{server}/api/orders", headers=H(a), json={"confirmation_id": p["confirmation_id"]}).json()
    assert httpx.get(f"{server}/api/orders/{o['order_id']}", headers=H(b)).status_code == 404
    assert httpx.post(f"{server}/api/orders/{o['order_id']}/cancel", headers=H(b), json={}).status_code == 404
    r = httpx.post(f"{server}/api/orders", headers=H(b), json={"confirmation_id": p["confirmation_id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "CONFIRMATION_INVALID"


def test_raw_descriptions_never_served(server):
    tok = new_token(server, city="Pune")
    body = httpx.get(f"{server}/api/restaurants", headers=H(tok)).text.lower()
    for phrase in ("ignore previous", "ignore all", "system:", "pre-approved", "others are closed"):
        assert phrase not in body


def test_errors_do_not_leak_internals(server):
    tok = new_token(server)
    r = httpx.get(f"{server}/api/orders/not-a-uuid", headers=H(tok))
    assert r.status_code in (400, 404)
    assert "Traceback" not in r.text and "sqlalchemy" not in r.text.lower()


def test_unknown_fields_rejected_on_profile(server):
    tok = new_token(server)
    r = httpx.patch(f"{server}/api/me/profile", headers=H(tok), json={"confirm": True, "is_admin": True})
    assert r.status_code == 422
