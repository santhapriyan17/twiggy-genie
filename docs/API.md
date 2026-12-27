# REST API

Base path `/api`. JSON in and out. Authenticated endpoints need `Authorization: Bearer <token>`. Errors use one shape:

```json
{ "error": { "code": "ALLERGEN", "message": "Paneer Tikka lists dairy.", "details": { "tokens": ["dairy"] } } }
```

Interactive schema: `GET /docs` (FastAPI OpenAPI UI) on a running server.

## Auth and profile

| Method | Path | Body / notes |
|---|---|---|
| POST | `/eval/token` | `{diet, allergens[], city, budget?}` → `{"token": "tg_…"}`. No auth; rate-limited. The token is also the MCP bearer token |
| POST | `/auth/signup` | `{email, password, diet, allergens[], city, budget?, address_line?, delivery_lat?, delivery_lng?}` → `{token}` |
| POST | `/auth/login` | `{email, password}` → `{token}` (rate-limited) |
| GET | `/me/profile` | Profile, including `untracked_allergens` and `ordering_blocked` |
| PATCH | `/me/profile` | `{diet?, allergens?, budget_inr?, clear_budget?, address_line?, delivery_lat?, delivery_lng?, confirm: true}`. `confirm=true` is required. Bumps the profile version, which makes open confirmations stale |

`diet` is one of `veg`, `jain`, `eggetarian`, `nonveg` (aliases such as `non-veg` are normalised). `city` is one of Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, Pune (aliases such as `bangalore` are normalised).

## Catalogue

| Method | Path | Notes |
|---|---|---|
| GET | `/restaurants` | Query: `query`, `restaurant_name`, `cuisine`, `veg_only`, `max_item_price_inr`, `min_rating`, `max_eta_minutes`, `spice` (mild/medium/spicy/very_spicy), `diet`, `limit` (1–20). Searches only the profile's city. Each result lists the top three safe dishes; `matched_unsafe` and `excluded_summary` explain what was filtered out and why |
| GET | `/restaurants/{id}/menu` | All 25 dishes with `orderable` and `blocked_reasons` for this user |

## Cart

| Method | Path | Body |
|---|---|---|
| GET | `/cart` | |
| POST | `/cart/items` | `{dish_id, quantity=1, mode="add"\|"set", replace_cart=false, extra_allergens[], diet?, max_item_price_inr?, order_max_total_inr?, max_eta_minutes?}`. `add` needs 1–50; `set` 0–50, where 0 removes. Constraints only tighten and persist on the cart |
| DELETE | `/cart` | Clears the cart and its constraints |

## Orders

| Method | Path | Body / notes |
|---|---|---|
| POST | `/orders/preview` | Optional constraint body. Returns the preview with `confirmation_id` (`cf_…`, valid 10 minutes), lines, total, ETA, delivery, limits, `requires_reconfirmation` and warnings |
| POST | `/orders` | `{confirmation_id}`. Returns `status: PLACED` with `order_id`, or `status: RECONFIRMATION_REQUIRED` with `reconfirmation_id` (`rc_…`, valid 5 minutes) when the subtotal is above ₹2000. Replays are idempotent (`idempotent_replay: true`) |
| GET | `/orders` | The user's orders |
| GET | `/orders/{id}` | Status, timeline, items, delivery snapshot, `cancellable` |
| GET | `/orders/{id}/events` | Live tracking (Server-Sent Events). `status` events (`{order_id, status, at}`) now and on every change, `ping` every 15 s while idle, `end` at DELIVERED or CANCELLED (or after 30 min). 404 for another user's order |
| POST | `/orders/{id}/cancel` | `{reason?}`. Allowed until preparation starts (at least `CANCEL_WINDOW_SECONDS`, default 120 s, after placement); idempotent |

## Genie

| Method | Path | Notes |
|---|---|---|
| POST | `/genie/sessions` | → `{session_id, version, state, history, constraints}` |
| GET | `/genie/sessions/{id}` | Same shape |
| GET | `/genie/usual` | `{usual: null}` or `{usual: {restaurant_name, times_ordered, items: [{name, quantity}], last_total_inr}}`: the restaurant ordered from most often (non-cancelled orders) and the latest order there. No ids |
| POST | `/genie/sessions/{id}/messages` | `{text, session_version}` → `text/event-stream`. Events: `trace` (tool, ok, error_code, latency_ms), `cart`, `preview` (without the confirmation ID), `order`, `approval`, `usage`, `message_delta`, `message` (`kind`: text/preview/placed), `done` (`session_version`, `state`), `error` (`SESSION_CONFLICT`: stale `session_version`; `SESSION_BUSY`: another turn on this session is running; `AGENT_TIMEOUT`: the turn exceeded `GENIE_TURN_TIMEOUT_SECONDS`). Tool traces redact `confirmation_id` |

## Admin (header `X-Admin-Token`)

| Method | Path | Body |
|---|---|---|
| POST | `/admin/restaurants/{id}` | `{is_open}` |
| POST | `/admin/dishes/{id}` | `{price_inr}` |

Each admin change bumps the catalogue version under the catalogue lock.

## Health

`GET /healthz` reports liveness. `GET /readyz` reports `ready` only when 120 restaurants and 3,000 dishes are seeded.

## Error codes

| HTTP | Codes |
|---|---|
| 401 | UNAUTHORIZED |
| 403 | FORBIDDEN |
| 404 | RESTAURANT_NOT_FOUND, DISH_NOT_FOUND, ORDER_NOT_FOUND, SESSION_NOT_FOUND |
| 409 | RESTAURANT_CLOSED, OUT_OF_CITY, DELIVERY_OUT_OF_RANGE, DIET_VIOLATION, ALLERGEN, ALLERGEN_UNVERIFIABLE, ALLERGEN_DATA_UNVERIFIED, ITEM_PRICE_LIMIT, ORDER_LIMIT_EXCEEDED, BUDGET_EXCEEDED, ETA_LIMIT_EXCEEDED, CONSTRAINT_CONFLICT, CART_RESTAURANT_MISMATCH, CART_EMPTY, CONFIRMATION_INVALID, CONFIRMATION_EXPIRED, CONFIRMATION_STALE, NOT_CANCELLABLE, SESSION_CONFLICT, SESSION_BUSY, EMAIL_TAKEN |
| 413 | request body over 64 KiB |
| 422 | INVALID_REQUEST, INVALID_QUANTITY (and FastAPI validation errors) |
| 429 | RATE_LIMITED |
| 500 | INTERNAL_ERROR |
| 504 | AGENT_TIMEOUT (Genie SSE `error` event) |
