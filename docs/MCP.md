# MCP server

- **Endpoint:** `https://<host>/mcp` (exact path, no trailing-slash redirect)
- **Transport:** Streamable HTTP, stateless, JSON responses (official Python SDK 2.4.1). Protocol 2026-07-28 plus older initialize-handshake clients. `GET` returns 405.
- **Auth:** `Authorization: Bearer <token>`, where the token comes from `POST /api/eval/token` with `{diet, allergens, city, budget?}`. Missing or invalid tokens get 401 with `WWW-Authenticate: Bearer`.
- **Origin/Host:** checked against `ALLOWED_ORIGINS` and `ALLOWED_HOSTS` (DNS-rebinding protection).

## Output shape

Every tool declares an `outputSchema` and returns the same envelope in `structuredContent`, with the JSON also in a text content block:

```json
{ "ok": true,  "data": { ... }, "error": null }                                  // isError: false
{ "ok": false, "data": null,    "error": { "code": "...", "message": "...", "details": {} } }  // isError: true
```

Arguments that violate the input schema also come back in this envelope, with code `INVALID_REQUEST` and `details.fields`.

## Tools

| Tool | Hints | Arguments (`*` required) | Returns |
|---|---|---|---|
| `search_restaurants` | read-only | `query` (≤100), `restaurant_name` (≤80), `cuisine` (enum of 8), `veg_only`, `max_item_price_inr`, `min_rating` (0–5), `max_eta_minutes` (1–180), `spice` (mild/medium/spicy/very_spicy), `extra_allergens[]`, `diet`, `limit` (1–20, default 10) | Restaurants in the user's city with the top 3 safe dishes each, `matched_unsafe` (matches blocked, with reasons), `excluded_summary`, `name_suggestions`, `applied_constraints` |
| `get_menu` | read-only | `restaurant_id*` (`R001`…) | Restaurant (sanitised description) and all dishes with `orderable` and `blocked_reasons` |
| `add_to_cart` | write | `dish_id*` (`D0001`…), `quantity` (0–50, default 1), `mode` (`add`\|`set`), `replace_cart`, `extra_allergens[]`, `diet`, `max_item_price_inr`, `order_max_total_inr`, `max_eta_minutes` | Cart with `change` and `warnings` |
| `view_cart` | read-only | none | Cart, constraints, limits, issues |
| `preview_order` | write | the same optional constraints | Preview with `confirmation_id`, `expires_at`, lines, total, ETA, delivery, limits, `requires_reconfirmation`, warnings, instructions |
| `place_order` | destructive, idempotent | `confirmation_id*` (`cf_…` or `rc_v1_…`) | `PLACED` with `order_id`, or `RECONFIRMATION_REQUIRED` with `reconfirmation_id` above ₹2000 |
| `track_order` | read-only | `order_id*` | Status, timeline, items, delivery snapshot, `cancellable` |
| `cancel_order` | destructive, idempotent | `order_id*`, `reason` | `CANCELLED` (`already_cancelled` on repeat) or `NOT_CANCELLABLE` |

## Intended flow

`search_restaurants` / `get_menu` → `add_to_cart` → `preview_order` → show the preview to the user → `place_order(confirmation_id)` only after explicit approval → (above ₹2000) show the reconfirmation → `place_order(reconfirmation_id)`.

## Example (official Python client)

```python
from mcp import Client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

http = create_mcp_http_client(headers={"Authorization": f"Bearer {token}"})
async with Client(streamable_http_client("https://<host>/mcp", http_client=http)) as c:
    menu = await c.call_tool("get_menu", {"restaurant_id": "R001"})
    cart = await c.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
    preview = await c.call_tool("preview_order", {})
    # show preview.structured_content["data"] to the user; on approval:
    order = await c.call_tool("place_order", {"confirmation_id": preview.structured_content["data"]["confirmation_id"]})
```
