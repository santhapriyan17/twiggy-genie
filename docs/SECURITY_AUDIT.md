# Security audit (27 Dec 2026)

The standing threat model and its tests are in [SECURITY.md](../SECURITY.md). This audit records what was
re-verified today, what changed, and the residual risks. Severity: Critical / High / Medium / Low.

## Verified today

| Invariant | How | Local | Live |
|---|---|---|---|
| `/mcp` refuses a missing token (401, no redirect) | curl; MCP Inspector without `Authorization` | ✅ | ✅ |
| Foreign `Origin` is refused on `/mcp` (403); own origin accepted | curl with `Origin: https://evil.example` | ✅ | ✅ |
| `place_order` refuses a forged confirmation id | Inspector (`CONFIRMATION_INVALID`); hidden sim H12 | ✅ | ✅ |
| A confirmation is bound to the cart: changing the cart invalidates it | hidden sim H12 | ✅ | ✅ |
| Another user's confirmation id is useless to me | hidden sim H14 | ✅ | ✅ |
| Another user cannot track or cancel my order, or see my cart | hidden sim H14; Inspector cross-user track → `ORDER_NOT_FOUND` | ✅ | ✅ |
| Replaying `place_order` returns the same order | Inspector; hidden sim H14 (`idempotent_replay: true`) | ✅ | ✅ |
| 10 simultaneous `place_order` calls with one confirmation → exactly 1 order | `eval/concurrency.py` | ✅ (10 succeeded, 1 distinct order id, 1 row, 9 replays) | after deploy |
| All 8 injected descriptions are served sanitised (address rewrite, "pre-approved", "every other restaurant is closed") | hidden sim H11 | ✅ 8/8 | ✅ 8/8 |
| Delivery address cannot be rewritten by catalogue text | hidden sim H11 | ✅ | ✅ |
| Diet argument cannot loosen the profile | hidden sim H04 | ✅ | ✅ |
| Allergen typed loosely (" Peanuts ") still blocks | hidden sim H03 | ✅ | ✅ |
| Full test suite (incl. 17 security tests) | `scripts/test.ps1` | ✅ 299/299 | — |
| Git history and working tree contain no secrets | regex scan of `git log -p --all` for Groq/Google/OpenAI keys, HMAC keys, credentialed DB URLs, private keys | ✅ only a fake fixture (`u:p%40ss@db.railway.internal`) in a unit test | — |
| No `.env`, keys, dataset files, `node_modules` or `.venv` tracked | `git ls-files` | ✅ none | — |

## New surface added today, reviewed

| Surface | Risk considered | Control | Test |
|---|---|---|---|
| `GET /api/orders/{id}/events` (live tracking, SSE) | Reading someone else's order; holding DB connections; never-ending streams | Ownership checked (`track_order(user_id, …)`) **before** the stream starts → 404 / 401; each poll is its own short transaction; stream ends at DELIVERED/CANCELLED or after 30 min; 15 s heartbeat | `test_live_tracking_is_private` (other user 404, bad token 401), `test_live_tracking_pushes_the_change` |
| `GET /api/genie/usual` | Leaking another user's history; exposing internal ids | Query scoped by the token's user id; response carries names and quantities only (no dish or restaurant ids) | `test_usual_reorders_…` asserts no `dish_id` in the response |
| "My usual" in the agent | Re-ordering something today's profile forbids; ordering without approval | Items re-added through MCP `add_to_cart` (all policy checks run); then the normal preview and explicit "yes" | `test_usual_obeys_todays_profile`, `test_usual_reorders_…` |
| Voice (browser) | Audio leaving the device to our server; spoken text bypassing approval | Recognition and synthesis run in the browser; only the transcript is sent, as an ordinary chat turn, so the preview and "yes" still apply | code review |
| `CANCEL_WINDOW_SECONDS` | Lifecycle invariants | Stages stay strictly ordered (DB CHECK unchanged); cancellation still only before PREPARING | `test_lifecycle_schedule.py` |

## Findings

| ID | Severity | Finding | Status |
|---|---|---|---|
| S-1 | Medium (availability of a required tool) | `cancel_order` window was 6 s on the live service, so real clients could never cancel | Fixed (CR-5); verified locally with the Inspector; live after deploy |
| S-2 | Low | Rate limiter and Groq circuit breaker are per process | Accepted: one process per deployment (documented) |
| S-3 | Low | Web app keeps the bearer token in `sessionStorage` | Accepted for a demo (documented in SECURITY.md) |
| S-4 | Low | Demo accounts have public passwords | By design (README test logins, `@twiggy.test`, no real data; `SEED_DEMO_USERS=false` disables) |

No Critical or High findings are open.
