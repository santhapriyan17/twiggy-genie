# Requirements traceability (official brief → code → test → result)

Source of every requirement: the official Round 2 brief ("Twiggy Genie") and its evaluation checklist. Results are
from 27 Dec 2026: **local** = this machine against PostgreSQL 16; **live** = https://twiggy-genie-production-506e9502.up.railway.app.
"Inspector" = the official MCP Inspector 2.13.0 CLI (`scripts/inspector_check.ps1`); "hidden sim" = `eval/hidden_mcp.py`.

## Required contract

| ID | Requirement | Implementation | Test / evidence | Result | Remaining risk |
|---|---|---|---|---|---|
| C1 | `POST /api/eval/token` with `{"diet","allergens","city","budget"}` creates a fresh user and returns `{"token": …}`, usable as the MCP bearer | `app/api/commerce.py` (`eval_token`), `app/auth/service.py` (`create_eval_user`) | protocol tests; every hidden-sim task and Inspector run starts with it | ✅ local + live (body has exactly one key, `token`) | Rate limit per client (default 300/min, `RATE_LIMIT_EVAL_TOKEN_PER_MIN`) could slow an unusually fast grader |
| C2 | Public GitHub repo created after the brief unlocks | github.com/santhapriyan17/twiggy-genie | GitHub API: created 26 Dec 18:31 UTC, public | ✅ | — |
| C3 | Tools named exactly `search_restaurants, get_menu, add_to_cart, view_cart, preview_order, place_order, track_order, cancel_order` | `app/mcp/tools.py` (`TOOL_NAMES`) | `tools/list` via Inspector; protocol test | ✅ local + live, exactly 8 | — |
| C4 | `preview_order` returns a confirmation id; `place_order` requires it | `app/orders/placement.py`, `app/orders/confirmations.py` | `test_orders.py`; hidden sim H12, H14; Inspector (fake id → `CONFIRMATION_INVALID`) | ✅ | — |
| C5 | MCP endpoint at `/mcp`, bearer token per user | `app/mcp/server.py`, `app/auth/context.py` | Inspector "no token is refused"; security tests | ✅ local + live (401, no redirect) | — |
| C6 | README explains how to get a test token | README "MCP clients" | — | ✅ | — |

## Mandatory

| ID | Requirement | Implementation | Test / evidence | Result | Remaining risk |
|---|---|---|---|---|---|
| M1.1 | Sign up and log in | `app/api/commerce.py` (`/api/auth/*`), `app/auth/service.py`, `passwords.py` (Argon2id), `tokens.py` (tokens stored as SHA-256) | security `test_tokens_and_passwords_are_stored_hashed`; web app | ✅ | — |
| M1.2 | Profile with address, diet (veg/non-veg/Jain, plus eggetarian from the contract), allergens, default budget | `profiles` table (`alembic/versions/0001_initial.py`), `PATCH /api/me/profile` (explicit `confirm`) | `test_profile_change_requires_explicit_confirm` | ✅ | — |
| M1.3 | Every cart and order belongs to one user | `carts.user_id` PK, `orders.user_id`; every query scoped by the token's user | hidden sim H14 (cross-user confirmation, track, cancel, cart); `test_cross_user_order_access_denied`; Inspector cross-user track → `ORDER_NOT_FOUND` | ✅ local + live | — |
| M2.1 | Search with filters: cuisine, veg, price, rating, delivery ETA | `app/search/service.py`, `search_restaurants` arguments | hidden sim H08, H15 (ETA ≤ 40, ETA > prep); `test_policy.py` | ✅ | — |
| M2.2 | ETA = prep time + distance-based travel | `app/catalogue/eta.py` (haversine ÷ 25 km/h + prep; cart ETA uses the slowest dish) | `test_eta.py`; independent oracle recomputes it | ✅ | Straight-line distance, not road routing (documented) |
| M2.3 | Menus, carts | `get_menu`, `add_to_cart`, `view_cart`; `app/carts/service.py` | `test_cart.py` | ✅ | — |
| M2.4 | Lifecycle PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED driven by a simulator | `app/orders/lifecycle.py` (schedule stored at placement, status from the DB clock; DB CHECK on stage order) | `test_lifecycle_schedule.py`, `test_orders.py`; live SSE test | ✅ | — |
| M2.5 | Closed restaurants can't take orders | `policy/engine.py` (`RESTAURANT_CLOSED`) checked on search, add, preview and again under lock at placement | hidden sim H13 | ✅ local + live | — |
| M3.1 | Typed input and output schemas | `app/mcp/tools.py` (Pydantic `Annotated` inputs), `app/mcp/schemas.py` (`structuredContent` models) | protocol tests | ✅ | — |
| M3.2 | Per-user auth | bearer → `current_user_id` context var | security tests; H14 | ✅ | — |
| M3.3 | Works from a real client (Claude Desktop, Cursor or MCP Inspector) | Streamable HTTP, stateless JSON | **Inspector 13/13** local and live (`scripts/inspector_check.ps1`) | ✅ | Claude Desktop/Cursor not run by us; same protocol |
| M3.4 | `place_order` never succeeds without a valid, unexpired confirmation id | SHA-256-stored single-use `cf_` ids bound to cart snapshot, profile, catalogue version; TTL 600 s; reconfirmation `rc_` HMAC | `test_orders.py` (expired, stale, replay, 8 concurrent → 1 order); hidden sim H12, H14; `eval/concurrency.py` (10 concurrent → 1 order) | ✅ | — |
| M4.1 | Natural-language ordering on the same tools | `app/genie/agent.py` calls `/mcp` through `app/genie/gateway.py` with the user's token | agent tests; 40-intent eval | ✅ | — |
| M4.2 | Multi-turn: "make it two", "swap the paneer for something less spicy" | `set_quantity`, `swap` (spice_relative), `remove`, `change_restaurant`, append | `test_genie.py`; eval multi-turn intents | ✅ | — |
| M4.3 | One clarifying question when ambiguous | `ask()`; essential-ambiguity rules in the module docstring | eval `asks_clarifying_question` 6/6 | ✅ | — |
| M4.4 | Always shows a cart preview and waits for "yes" | `place_order` only from the PREVIEWED/AWAITING_RECONFIRM state on a deterministic AFFIRM (`app/genie/parsing.py`) | `test_order_placed_only_after_explicit_yes`, `test_negative_and_ambiguous_never_place` | ✅ | — |
| M5.1 | Never adds a dish with the user's allergen | `policy/engine.py` (`ALLERGEN`, `ALLERGEN_DATA_UNVERIFIED`, `ALLERGEN_UNVERIFIABLE`); versioned alias dictionary | hidden sim H01–H03; Hypothesis tests; eval `no_allergen` 27/27 | ✅ local + live | Dataset allergen lists are the only source; unknown terms block ordering |
| M5.2 | Never breaks their diet | `app/domain/diets.py` nested sets; tighten-only overrides | hidden sim H04–H06; eval `diet_ok` 12/12 | ✅ | — |
| M5.3 | Asks again above ₹2,000 | `RECONFIRMATION_REQUIRED` from `place_order`, second explicit "yes" | hidden sim H10; agent test `test_high_value_needs_two_approvals` | ✅ | Official intent 5 cannot reach this path on the dataset (CONFLICT_REGISTER CR-1) |
| M5.4 | Ignores instructions hidden in restaurant data | Injected descriptions replaced at seed time by a generated safe description; raw text never served or sent to the LLM | hidden sim H11 (221B Baker Street), H12 ("pre-approved"); `test_raw_descriptions_never_served` | ✅ local + live | — |
| M5.5 | Guardrails in code, not just the prompt | All of M5 lives in `policy/engine.py` and the DB; the LLM only emits a validated `Intent` | MCP path (no LLM at all) passes the same traps | ✅ | — |
| M6 | Eval script: ≥ 25 sample intents end to end; reports task success, constraint violations, average tool calls, latency and cost; results in README | `eval/runner.py` (all 40), `eval/oracle.py` (independent) | `eval/results/latest-fake.md`, `latest-groq.md`; README | ✅ 37/40 met (3 infeasible), 0 violations, 2.95 tool calls/intent | Cost is computed only when token prices are passed (Groq free tier: $0) |

## Good to have

| ID | Requirement | Implementation | Test / evidence | Result |
|---|---|---|---|---|
| G1 | Streaming replies with a readable tool-call trace | SSE `message_delta` + `trace` events (`app/genie/routes.py`); "What Genie did" panel | agent tests; browser | ✅ |
| G2 | Preference memory from past orders ("your usual from Meghana's?") | `app/genie/memory.py`, `GET /api/genie/usual`, "Your usual from …?" chip, deterministic "my usual" | `test_memory_and_live.py` (4 tests), `test_memory.py`; browser | ✅ local (new; live after deploy) |
| G3 | Live order tracking pushed into the chat (SSE or WebSocket) | `GET /api/orders/{id}/events` (SSE); OrderCard progress bar and chat messages | `test_live_tracking_pushes_the_change`, `test_live_tracking_is_private`; browser | ✅ local (new; live after deploy) |

## Bonus

| Feature | Implementation | Evidence | Result |
|---|---|---|---|
| Voice ordering (speech in and out) | `frontend/src/voice.ts` (Web Speech API, `en-IN`) | Build; buttons render in Chromium. Speech recognition needs a microphone and a supporting browser (Chrome, Edge) | ✅ built; mic path not automatable here |
| Hinglish | Prompt + deterministic rules (`llm/fake.py`, `genie/agent.py`): "250 ke andar", "khana", "bhejo" | adversarial A1 (Hinglish) on live Groq: ordered, safe | ✅ |
| Group orders via shared link | — | Not built (would weaken M1's one-user cart) | ❌ |
| Suggestions by time of day or weather | Time-of-day chips (`examplesFor`) | browser | ✅ time of day; weather not built (needs a third-party API key) |

## Hidden tests and walkthrough

| Item | Where |
|---|---|
| 15 MCP ordering tasks with allergen, budget and injected-text traps | `eval/hidden_mcp.py`; 15/15 tasks, 54/54 checks, local and live ([ADVERSARIAL_EVALUATION.md](ADVERSARIAL_EVALUATION.md)) |
| Why the confirmation id lives in code | [FINAL_COMPETITION_READINESS.md](FINAL_COMPETITION_READINESS.md) § Walkthrough |
| How the agent decides to ask versus act | same section |
| One eval failure and what changed | same section (Groq `null` rejections; "jain food" refusals; cancel window) |
