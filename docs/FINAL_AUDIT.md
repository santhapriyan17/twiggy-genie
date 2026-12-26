# Final audit (25 Dec 2026)

Scope: the repository in this folder, inspected file by file before any change. Priorities: P0 = can cause an unsafe
order, a wrong evaluation result or an outage; P1 = correctness or robustness gap; P2 = polish.

## 1. Existing architecture (kept)

One modular monolith (FastAPI + official MCP Python SDK 2.4.1 + SQLAlchemy async Core + psycopg 3 + PostgreSQL +
Alembic), one process:

| Layer | Module | Role |
|---|---|---|
| Policy | `app/policy/engine.py` | Pure, deterministic dish and whole-cart rules (diet, allergens, availability, city, distance, price, ETA, budgets) |
| Domain vocab | `app/domain/{allergens,diets}.py`, `allergen_aliases.v1.json` | Versioned allergen dictionary (LISTED / NO_LISTED / UNVERIFIED), nested diet permission sets |
| Commerce | `app/carts`, `app/orders`, `app/search`, `app/catalogue` | Cart mutations with full-cart validation, preview/confirmation, idempotent placement, lifecycle simulator |
| MCP | `app/mcp/{server,tools,schemas}.py` | Exactly the 8 tools at exactly `/mcp`, typed input and output schemas, bearer auth, Host/Origin checks |
| Genie | `app/genie/*` | Deterministic state machine; the LLM only produces a validated `Intent`; calls the same `/mcp` as external clients |
| Eval | `eval/oracle.py`, `eval/runner.py` | Oracle that imports nothing from the app; runner drives Genie end to end |

## 2. Working functionality (verified before this pass by the previous team; re-verified where marked in IMPLEMENTATION_STATUS.md)

Snapshot-bound, single-use, expiring confirmations (`cf_` random IDs stored as SHA-256; `rc_` HMAC
reconfirmations); `one_live_preview_per_user` index; lock order catalogue → cart → profile → confirmation; DB
CHECK constraints for diet/jain, allergen status, lifecycle order and cancellation window; idempotent replay of
`place_order`; tighten-only constraints; injected restaurant descriptions replaced by a generated safe description.

## 3. Confirmed defects and gaps

| ID | Pri | Finding | Evidence | Resolution |
|---|---|---|---|---|
| A | P0 | Genie held a DB transaction and `SELECT … FOR UPDATE` on the session for the whole turn, including LLM and MCP calls; the MCP tools need their own connections, so concurrent turns could exhaust the pool | `genie/routes.py` (old `async with transaction(): load_session(lock=True) … agent.run …`) | Short-transaction lease (`genie/sessions.py`, migration `0002_session_lease`), turn timeout, lease expiry and recovery, `SESSION_BUSY`. Test: `tests/agent/test_lease_pool.py` |
| B | P0 | Oracle matched English problem strings (`"violates"`, `"contains"`, `"> "`) to derive verdicts; no allergen canonicalisation of its own; safe refusal and completion conflated; no profile-budget check on previews | old `eval/runner.py`, `eval/oracle.py` | Structured `Violation(code, severity)`, oracle-owned allergen table, independent diet sets, profile + request budget, order-vs-preview check, separate metrics |
| C | P0 | Official intent 5 (Pune, budget 400, 10 paneer biryanis, expects >₹2,000 reconfirmation) | Pune has **no biryani at all** in the dataset (0 of 68 paneer biryanis; 0 biryanis of any kind); 10 × cheapest paneer biryani (₹184) = ₹1,840 > ₹400 anyway | Reported as infeasible on the dataset under any budget reading; budget stays a hard cap; supplementary 5b (Mumbai, no budget) reported separately |
| D | P0 | Dataset audit reported "duplicate names" as 882 in one place and 739 in another | both are right under different definitions | Re-audited with explicit definitions: 739 same-restaurant groups, 882 extra records, 1,036 pairs; full field-by-field JSON/CSV comparison: 0 mismatches. `data/audit/dataset_audit.{json,md}` |
| E | P0 | Code and docs pointed at `data/source/twiggy_genie_v1`, the dataset is at `data/source/original` | `config/settings.py`, conftest, runner, Dockerfile | Single root `TWIGGY_DATA_DIR` (default `data/source/original`), clear error when missing, ZIP verification |
| F | P1 | Public SSE `trace` events carried `place_order`'s `confirmation_id` | `genie/gateway.py` `trace()` | Redacted; test `test_place_order_trace_redacts_confirmation` |
| G | P1 | Genie replaced the whole cart on every new dish ("add a dessert" dropped the main course) and added quantities ("3 butter chicken" with 2 in the cart became 5) | `agent.order` → `add_and_preview(replace=True, mode='add')` | Append intent, same-restaurant append first, explicit question before replacing a cart from another restaurant, `mode='set'` for a stated count, "change the restaurant" |
| H | P1 | A Gemini failure made Genie say "rephrase" with no fallback; no retry; unverified default model id `gemini-helium` | `llm/gemini.py`, `config/settings.py` | Classified errors, bounded retries, deterministic rule-based fallback reported in the `usage` event, no default model id, automatic function calling disabled, `scripts/check_gemini.py` |
| I | P1 | No timeout around MCP tool calls from Genie; an unknown `place_order` outcome was treated as a failure | `genie/gateway.py`, `agent.place` | Per-call timeout; unknown outcome keeps the approval and offers an idempotent retry |
| J | P1 | User-typed address fragments (flat numbers, roads, PIN codes) could reach the LLM | `llm/sanitize.py` | Extra redaction patterns |
| K | P1 | Preview text lacked unit prices and fees | `genie/templates.py` | Unit price, subtotal, fees ₹0 (none are defined), total, approximate-location label |
| L | P2 | Windows developer scripts missing | — | `scripts/*.ps1` |

## 4. Missing requirements (from the brief / directive) and status

Open-hours enforcement: the dataset README does not define `open_hours` semantics or a timezone; `is_open` is the
documented availability flag and is enforced; `open_hours` (including 12 restaurants with overnight `18:00-02:00`) is
shown as information. Rationale in DECISIONS.md. Signup/login UI and address onboarding: see IMPLEMENTATION_STATUS.md.

## 5. Dependency risks

- Local machine: Python 3.14 (image: 3.13-slim). `requires-python >=3.13`; pinned wheels exist for both.
- No Docker and no PostgreSQL on the build machine; a portable PostgreSQL was used for local verification (see
  IMPLEMENTATION_STATUS.md). The Docker build itself is unverified here.
- `google-genai` is only imported when `LLM_PROVIDER=gemini`.

## 6. Security risks reviewed

Prompt injection in catalogue text (descriptions never reach the LLM or clients raw); LLM-authorised actions (none:
`place_order` is reachable only from the deterministic AFFIRM branch); confirmation capability leakage (redacted from
traces, never sent to the LLM, hashed at rest); cross-user access (every query is scoped by the token's user id);
DNS rebinding (Host and Origin allowlists on `/mcp`); body size limits on REST and MCP; per-process rate limits
(limitation: not shared across replicas).

## 7. Performance risks

Session-lock pool starvation (fixed, A). Per-process rate limiter and in-process catalogue reads are fine for one
replica. Search loads a city's dishes (≤ 500 rows) per call; measured latencies are in EVALUATION.md.

## 8. Deployment risks

Deployment needs the team's Railway account and a Gemini key; neither is available here. The container fetches the
dataset from the official URL with a pinned SHA-256 at start (`--download`), because the dataset is not committed.

## 9. Verification commands

```powershell
.\scripts\verify.ps1          # compile, lint, unit tests, dataset audit
.\scripts\test.ps1            # full pytest suite against PostgreSQL (TEST_DATABASE_URL)
python eval\runner.py --base-url http://127.0.0.1:8000
```
