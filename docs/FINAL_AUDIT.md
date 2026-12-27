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

Deployed on Railway on 27 Dec 2026 (see DEPLOYMENT_VERIFICATION.md); the LLM provider is Groq `openai/gpt-oss-20b`.
The container fetches the dataset from the official URL with a pinned SHA-256 at start (`--download`), because the
dataset is not committed. Remaining risks: Railway Trial credit running out before 31 Jan (plan, not code); Railway
`railway.json` config-as-code is supported until 1 Jan 2027 per Railway's notice; Groq free tier is 100 requests/day.

## 9. Final competition-readiness pass (27 Dec 2026)

The official brief was re-read line by line against the code (matrix: [REQUIREMENTS_TRACEABILITY.md](REQUIREMENTS_TRACEABILITY.md)).

| ID | Pri | Finding | Evidence | Resolution |
|---|---|---|---|---|
| M | P1 | `cancel_order` was effectively unusable for real MCP clients on the live service: with `SIM_TIME_SCALE=0.1` an order reached PREPARING **6 s** after placement, so a client or agent that cancels after a few seconds of thought always got `NOT_CANCELLABLE` | Official MCP Inspector 2.13.0 against the live URL: place → cancel returned `NOT_CANCELLABLE`, order already PREPARING | `CANCEL_WINDOW_SECONDS` (default 120 s real time): PREPARING and later stages shift so the cancel window never closes sooner; stage order and gaps unchanged, DB CHECKs hold. Tests `tests/unit/test_lifecycle_schedule.py`; Inspector re-run: `cancel_order → CANCELLED` |
| N | P1 | G2 preference memory ("your usual from Meghana's?") not implemented | brief, Good-to-have G2 | `app/genie/memory.py`, `GET /api/genie/usual`, deterministic "my usual" handling in the agent; items re-added through MCP `add_to_cart`, normal preview and "yes". Tests `tests/agent/test_memory_and_live.py`, `tests/unit/test_memory.py` |
| O | P1 | G3 live order tracking pushed into the chat not implemented (manual "Check status" only) | brief, Good-to-have G3 | `GET /api/orders/{id}/events` (SSE, ownership checked before streaming); web app posts each status change into the chat with a progress bar. Tests in `test_memory_and_live.py` |
| P | P2 | Bonus voice ordering and time-of-day suggestions absent | brief, Bonus | Browser Web Speech API (speech in, `en-IN`) and speechSynthesis (speech out); suggestions by local hour. Frontend only; a spoken order is the same chat turn, so preview and "yes" still apply |
| Q | P2 | No external-client verification of all eight tools | gate 5 | `scripts/inspector_check.ps1` drives all 8 tools through the official MCP Inspector CLI: 13/13 local and live |
| R | P2 | No reproducible simulation of the 15 hidden MCP tasks | brief, hidden tests | `eval/hidden_mcp.py`: 15 tasks, 54 checks, expected outcomes from the raw dataset; 15/15 local and live |

Not changed, with reasons: multiple server workers (throughput levels off at ~20 MCP calls/s locally, latency grows
linearly with concurrency, 0 errors; adding workers would make the in-memory rate limiter per-process and is a
process-model change on deadline day; the hidden tests are sequential). Group orders (bonus) not built: shared carts
across users would weaken the one-user-per-cart invariant of M1.

## 10. Verification commands

```powershell
.\scripts\verify.ps1          # compile, lint, unit tests, dataset audit
.\scripts\test.ps1            # full pytest suite against PostgreSQL (TEST_DATABASE_URL)
python eval\runner.py --base-url http://127.0.0.1:8000
```
