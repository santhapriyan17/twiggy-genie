# Architecture

## Components

```
Browser (React)          MCP clients (judges, IDEs)
   │  REST + SSE              │  Streamable HTTP, Bearer token
   ▼                          ▼
┌──────────────────────── one ASGI process ─────────────────────────┐
│ exact-path dispatcher: "/mcp" → MCP app, everything else → FastAPI │
│                                                                    │
│ FastAPI: /api/*  (commerce REST, auth, admin, Genie)               │
│ MCP app: BearerAuthMiddleware → MCPServer (stateless, JSON)        │
│                                                                    │
│ Genie agent ──(official MCP client, user's own token)──► /mcp      │
│      │ text → Intent                                               │
│      ▼                                                             │
│ LLM adapter (Groq | Gemini | FakeLLM fallback), sanitised text only│
│                                                                    │
│ Services: search · carts · orders/placement · lifecycle · auth     │
│ Policy engine (pure functions) · allergen dictionary · ETA service │
└───────────────────────────────┬────────────────────────────────────┘
                                ▼
                         PostgreSQL 16
```

- **One process, two surfaces.** REST and MCP call the same service functions, so the rules cannot drift apart. A small ASGI dispatcher routes `/mcp` and `/mcp/` straight to the MCP app. Mounting under FastAPI produced a 307 redirect on `POST /mcp` in the SDK spike.
- **Genie uses MCP, not internal calls.** The agent opens an official `mcp.Client` against `INTERNAL_MCP_URL` with the end user's bearer token. Genie therefore has exactly the permissions and rules that any external MCP client has, and every step appears in the tool trace.
- **MCP transport.** The official Python SDK 2.4.1 runs in stateless Streamable HTTP mode with JSON responses (`stateless_http=True`, `json_response=True`). It serves protocol 2026-07-28 and older initialize-handshake clients. `GET /mcp` returns 405, there are no sessions, and DNS-rebinding protection checks Host and Origin.

## Source layout (backend/app)

| Package | Responsibility |
|---|---|
| `config` | `Settings` from environment (pydantic-settings) |
| `database` | single async engine, `transaction()` context |
| `domain` | allergen dictionary (versioned JSON), diet sets, vocab, error codes, frozen models |
| `catalogue` | dataset loader, read repository, ETA service, description sanitising, admin changes |
| `policy` | deterministic rules H0–H8 plus cart rules, ranking |
| `auth` | tokens (hashed), Argon2id passwords, profiles, request context |
| `carts` | constraint tightening, cart mutation with full re-validation |
| `search` | search and menu with per-dish policy evaluation |
| `orders` | confirmations, preview, placement, lifecycle, cancellation |
| `mcp` | tool registration, strict output schemas, server and auth middleware |
| `api` | REST routers, dependencies |
| `genie` | intent model, approval parser, templates, sessions, agent state machine, SSE routes, MCP gateway |
| `llm` | client protocol, Groq adapter (strict JSON Schema, circuit breaker), Gemini adapter, FakeLLM, `FallbackLLM`, shared system prompt, history sanitiser |
| `observability` | audit log writer, JSON logging, in-process rate limiter |

## Data model (migration 0001)

- `users`, `user_profiles` (diet, canonical allergens, untracked allergen terms, alias dictionary version, budget, delivery point, **version**), `auth_tokens` (SHA-256 of token only).
- `catalogue_state`: a singleton row holding the catalogue **version**. A statement-level trigger on `restaurants` and `dishes` bumps it on every change.
- `restaurants` keeps the raw description for audit only and never selects it. Served text is `safe_description`, built from cuisine and city. `injection_flag` is also stored. `dishes` holds base name, variant, allergens and allergen status.
- `carts` holds the session constraints (order cap, item cap, max ETA, extra allergens, diet override) and a **version**. `cart_items` has quantity 1–50.
- `confirmations`: `id_hash` (SHA-256 of the ID), kind preview/reconfirm, status ISSUED/CONSUMED/REVOKED, the cart, profile, catalogue and alias versions, snapshot hash, HMAC key id, expiry and outcome. A partial unique index allows one live preview per user.
- `orders` holds an immutable snapshot (lines, prices, delivery point, constraints), the snapshot hash and a precomputed status schedule. `order_items` holds name and price snapshots.
- `genie_sessions` (state, pending, history, **version**, and from migration 0002 `lease_owner` / `lease_expires_at`, which are both set or both NULL), `audit_log`.

## Hard rules (policy/engine.py)

Per dish, all must pass: H0 no untracked profile allergen · H1 restaurant `is_open` · H2 same city · H3 within 30 km · H4 diet class allowed · H5 allergen data verified · H6 no blocked allergen · H7 item price limit · H8 dish ETA limit.

Per cart: one restaurant, cart ETA limit, order cap (`ORDER_LIMIT_EXCEEDED`), profile budget (`BUDGET_EXCEEDED`). A subtotal above ₹2000 that passes both caps requires reconfirmation. The dataset has no fees, so the threshold applies to the subtotal.

ETA is one shared service: `max(prep_minutes) + ceil(haversine_km / 25 km/h × 60)`, from the restaurant to the profile's delivery point. Eval users get the mean of their city's restaurant coordinates, labelled "approximate".

## Placement flow and locking

All mutating paths take row locks in one fixed order, which prevents deadlocks:

`catalogue_state FOR SHARE → carts FOR UPDATE → user_profiles FOR SHARE → confirmations FOR UPDATE`

Catalogue writers take `catalogue_state FOR UPDATE`, so a price or open-status change can never interleave with validation and order insert.

1. `preview_order` tightens constraints and validates the whole cart. It builds a canonical snapshot, revokes older live confirmations, and stores a new `cf_…` ID (only its hash), the versions and the snapshot hash. Expiry is 10 minutes.
2. `place_order(cf)`:
   - Missing or revoked → `CONFIRMATION_INVALID`.
   - Consumed → idempotent replay of the same result.
   - Expired → `CONFIRMATION_EXPIRED`.
   - Any changed version or snapshot → `CONFIRMATION_STALE` with a reason.
   - Otherwise it re-evaluates. Above ₹2000 it consumes the preview and issues `rc_<kid>_…`, an HMAC of the preview hash and snapshot hash, which is deterministic and replay-safe and expires in 5 minutes. Below the threshold it inserts the order, consumes the confirmation and clears the cart.
3. `place_order(rc)` places the order under the same checks. An expired reconfirmation is never renewed; the user must preview again.

Eight concurrent `place_order` calls with one ID produce exactly one order (tested).

## Order lifecycle

Status times are fixed when the order is placed: PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED, scaled by `SIM_TIME_SCALE`. Status is derived from database `now()`. Cancellation is allowed until PREPARING starts and is idempotent; PREPARING is never sooner than `CANCEL_WINDOW_SECONDS` (default 120 s, real time) after placement, with the later stages shifted by the same amount.

Live tracking (`GET /api/orders/{id}/events`, SSE): ownership is checked before streaming; the server re-reads the order every 2 s in a short transaction and pushes only changes until DELIVERED or CANCELLED. The web app posts each change into the chat.

## Genie agent

States: IDLE, CLARIFYING, PROPOSED, PREVIEWED, AWAITING_RECONFIRM, PLACED.

- While a preview is pending, a deterministic parser classifies the reply as AFFIRM, NEGATIVE, MODIFY or AMBIGUOUS. Only AFFIRM calls `place_order`. MODIFY (for example "yes but make it 3") drops the old confirmation without consuming it and builds a new preview. AMBIGUOUS and questions keep the preview pending.
- Otherwise the LLM returns an `Intent` (strict Pydantic model). The agent then merges constraints (tighten only), checks for ambiguity, searches, adds to the cart and previews. A refusal comes with a related, safe alternative when one exists (the request minus the blocked ingredient, then the same cuisine), and never with an unrelated dish.
- Requests to relax allergy or diet rules are refused and pointed to profile settings.
- Replies that carry safety or transaction content (previews, refusals, limits, confirmations) come from templates, never from the LLM.
- A cart from one restaurant is never silently replaced. A request for a dish from another restaurant moves to PROPOSED and asks first. "Add a …" appends to the current cart and uses set semantics for repeated dishes.
- Preference memory (`genie/memory.py`): "my usual" is detected without the model; the usual is the restaurant ordered from most often in the user's last 20 non-cancelled orders, with the latest order's items. They are re-added through MCP `add_to_cart`, so today's rules apply, then previewed; nothing is placed without "yes".
- Tool traces sent over SSE redact `confirmation_id`. Before user text reaches the LLM, the history sanitiser removes tokens, confirmation IDs, emails, phone numbers, address fragments and PIN codes.

### Session lease (migration 0002)

No database transaction stays open during an LLM or MCP call:

1. A short transaction loads the session without locking it.
2. `acquire` is a single conditional `UPDATE`. It sets `lease_owner` (a random UUID) and `lease_expires_at`, but only if `version` equals the client's `session_version` and no live lease exists. Otherwise it returns `SESSION_CONFLICT` (stale version) or `SESSION_BUSY` (another turn holds the lease).
3. The agent runs with no transaction open. It is bounded by `GENIE_TURN_TIMEOUT_SECONDS` (timeout → `AGENT_TIMEOUT`), and each MCP call is bounded by `MCP_CALL_TIMEOUT_SECONDS` (timeout → `MCP_UNAVAILABLE`; the agent keeps the preview and asks the user to retry, because `place_order` is idempotent).
4. `commit` writes the new state with `WHERE lease_owner = :owner AND version = :v`, increments `version` and clears the lease. A `finally` block releases a lease that is still held.
5. The lease lasts as long as the turn timeout plus 30 s, so a crashed worker's lease expires and the session recovers.

The tests cover this with a pool of 2 connections, 8 concurrent slow turns, and a check that `pg_stat_activity` shows no long "idle in transaction" connection.

## LLM path

```
user text ─► sanitiser (tokens, IDs, emails, phones, addresses, PINs removed) ─► FallbackLLM
                                                                                 ├─ GroqClient  (strict JSON Schema, breaker)
                                                                                 └─ FakeLLM     (on any LLMError)
            ─► Intent (Pydantic, extra="forbid") ─► deterministic agent ─► MCP tools ─► policy engine
```

The usage event of every turn names the provider and model that actually answered. A fallback turn says `fake`, with `fallback_reason` (for example `rate_limited`) and `fallback_from: groq:openai/gpt-oss-20b`. MCP tools never touch this path.

## Trade-offs

| Choice | Gain | Cost / limit |
|---|---|---|
| One process for REST, MCP and the web app | One deploy and one rules engine; Genie and external clients share every check | Scales vertically; the rate limiter and Groq breaker are per process |
| Genie calls its own `/mcp` over HTTP | Genie can do exactly what a judge's MCP client can; a truthful tool trace | About 5–15 ms per tool call of loopback overhead |
| LLM extracts intent only; replies and safety are deterministic | Hidden allergen, budget and injection traps cannot be talked past; reproducible | Less conversational variety than free-form LLM replies |
| Strict JSON Schema + Pydantic, with a rule-based fallback | Invalid output is never acted on; quota exhaustion degrades gracefully | Fallback understanding is narrower than the model's |
| Snapshot-bound confirmations (hash only, one live preview) | No order differs from what the user approved; replays are idempotent | Any cart or profile change needs a fresh preview |
| Session lease instead of a held row lock | Slow model calls cannot exhaust the pool | A second message during a running turn gets `SESSION_BUSY` |
| Catalogue from the pinned official dataset, `is_open` authoritative | Matches the judges' data exactly | No time-of-day opening logic (`open_hours` semantics are undefined) |
| Stateless MCP (no protocol sessions) | Works behind any proxy and restarts freely | No server-initiated notifications |
