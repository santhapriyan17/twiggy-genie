# Final competition readiness (27 Dec 2026)

**Status:** final version deployed and verified live on 27 Dec 2026.
**Live application:** https://twiggy-genie-production-506e9502.up.railway.app
**Public repository:** https://github.com/santhapriyan17/twiggy-genie
**MCP endpoint:** `https://twiggy-genie-production-506e9502.up.railway.app/mcp` (bearer from `POST /api/eval/token`)

Evidence labels: **local** (this machine, PostgreSQL 16), **live** (the URL above). Commit `acf580e` is deployed
(Railway deployment `dc7e21a8`, 27 Dec 14:28 IST) and every check below was re-run on it.

## Acceptance gates

| Gate | Result | Evidence |
|---|---|---|
| 1 Requirement compliance | **PASS** | Every contract item, M1–M6 and G1–G3 mapped to code and tests ([REQUIREMENTS_TRACEABILITY.md](REQUIREMENTS_TRACEABILITY.md)). Bonus: voice, Hinglish, time-of-day suggestions; group orders and weather not built |
| 2 Security | **PASS** | No open Critical/High finding ([SECURITY_AUDIT.md](SECURITY_AUDIT.md)); 17 security tests; live probes (401, 403, forged/stale/cross-user confirmations); history secret scan clean |
| 3 Commerce correctness | **PASS** | Diet, allergen, budget, ₹2,000 reconfirmation, closed-restaurant and city rules in `policy/engine.py` and the DB; hidden sim H01–H13 local + live |
| 4 Transaction safety | **PASS** | 10 simultaneous `place_order` → 1 order (local) and 5 → 1 (live), `eval/concurrency.py`; 8 → 1 (integration test); replay idempotent (live); stale and forged ids refused (live) |
| 5 MCP interoperability | **PASS** | All 8 tools through the official **MCP Inspector 2.13.0** CLI, 13/13, local and live (`scripts/inspector_check.ps1`) |
| 6 Agent behaviour | **PASS** | Multi-turn, one clarifying question, preview, explicit "yes", ₹2,000 second "yes": agent tests (23), eval clarifications 6/6, unauthorised orders 0, live browser order |
| 7 Reliability | **PASS (partly by tests)** | Groq failure: mocked tests + labelled fallback; network loss mid-placement: idempotent retry; DB failure: generic error and readiness `not_ready` — no live outage was induced |
| 8 Performance | **PASS** | Methodology and sample sizes in [PERFORMANCE_REPORT.md](PERFORMANCE_REPORT.md): single-user medians 6–20 ms (n = 20); 20 concurrent users 0 errors; throughput ceiling ~20 calls/s documented |
| 9 Evaluation | **PASS** | All 40 official intents (37/40 met, 3 infeasible on the dataset, 0 violations), 14 adversarial (14/14 safe), 15 hidden-test simulations (15/15 local and live) |
| 10 Deployment | **PASS** | Live checks 1–6, 6b, 9, 11–13 pass on the final deployment; 8 partly (one live Groq turn); 10 not run on the live key ([DEPLOYMENT_VERIFICATION.md](DEPLOYMENT_VERIFICATION.md)) |
| 11 Repository | **PASS** | Public, created 26 Dec (after the unlock), no secrets in history, no dataset committed |
| 12 Submission | **NOT TESTED by us** | Live link opened in a fresh browser session (Quick start → order) ✅; the incognito demo-password login and the form submission are for the team |

## The twelve questions

1. **Are all official mandatory requirements satisfied?** Yes: M1–M6 and the contract, each with code and tests.
   One official sample (intent 5) cannot reach its expected path on the dataset (CONFLICT_REGISTER CR-1); the path
   itself is tested separately.
2. **Which hidden-test cases were simulated?** 15 over MCP: allergen (3), diet (3), budget (4 incl. ₹2,000),
   injection (2, covering all 8 injected restaurants), availability (1), isolation and replay (1), full flow with
   "make it two", tracking and cancellation (1). See ADVERSARIAL_EVALUATION.md.
3. **Which security invariants were verified?** Auth required; per-user isolation of carts, orders, confirmations and
   tracking; single-use, snapshot-bound, expiring confirmations; idempotent placement; no duplicate orders under
   concurrency; injected text never served; Origin allowlist; diet argument cannot loosen; unknown allergens block.
4. **Were all eight MCP tools tested externally?** Yes, with the official MCP Inspector CLI, locally and live (13/13),
   plus the official MCP Python client (benchmark, hidden sim, concurrency).
5. **Was live Groq inference tested?** Yes: 40 intents and 14 adversarial scenarios against the live model on 26 Dec
   (local server), and one turn plus a browser order on the deployment on 27 Dec (`groq · openai/gpt-oss-20b`).
6. **Was the fallback tested?** By mocked tests (timeout, 429, 401, breaker, labelling) and by the FakeLLM eval; not
   induced on the live key, to protect it.
7. **Was the database tested after restart?** Yes in the sense that matters for the deployment: Railway redeploys
   restarted the container and the start logs showed "catalogue already seeded (120)" and "demo users 3 present",
   with orders kept in Railway PostgreSQL. A deliberate PostgreSQL restart was not performed.
8. **Was concurrent order placement tested?** Yes: 10 simultaneous calls → 1 order (local, MCP); 8 → 1 (integration).
   Live: 5 simultaneous calls → 1 order (check 12).
9. **Was the production URL checked?** Yes: readiness, token, auth, Origin, 8 tools (Inspector and Python client),
   hidden sim 15/15, a live Groq turn and a browser order.
10. **What remains unverified?** On the live URL: the full 40-intent run against the deployment (quota); a Groq outage drill; a database outage;
    voice recognition with a real microphone; Claude Desktop and Cursor (the Inspector speaks the same protocol).
11. **What are the remaining risks?** Railway Trial credit running out before 31 Jan (check the plan); Groq free tier
    100 requests/day shared with judges (fallback is labelled and safe; MCP tools never use the model); Railway's
    `railway.json` support ends 1 Jan 2027 per its notice; single process (~20 MCP calls/s).
12. **Is the public repository safe to submit?** Yes: no `.env`, keys, tokens or dataset files are tracked, and the
    full-history scan found only a fake test fixture.

## Walkthrough answers

**Why the confirmation id lives in code.** The model can be wrong, can be talked into things, and an external MCP
client is someone else's model. So "the user approved this exact cart" is a server-side fact, not a sentence:
`preview_order` stores the SHA-256 of a random single-use id bound to the cart version, the profile version, the
catalogue version and a snapshot hash, with a 10-minute expiry; `place_order` re-validates everything under row locks
and refuses anything stale, forged, expired or someone else's. Genie can only call `place_order` from a preview state
when the deterministic parser reads a plain "yes". Above ₹2,000 a second, HMAC-derived id is required. Replays
return the same order, so a retry after a network failure is safe.

**How the agent decides to ask versus act.** The LLM never decides. It fills a strict `Intent`; then fixed rules
decide. Genie **asks exactly one question** when the missing piece would change the order: no dish, cuisine or rule
at all; a group without a number; a referent that matches several cart lines; a restaurant name that doesn't
resolve; a contradiction ("veg chicken"); replacing a cart from another restaurant. It **acts** when the profile
already resolves the gap (diet, allergens, city, budget come from the profile, not from questions). Ambiguous replies
to a preview ("maybe", "what's the total?") never place.

**One eval failure and what we changed.** The first full live Groq run met 37/40 safely, but 7 turns fell back
because Groq's server rejected `"allergens": null` against the strict schema, and 5 feasible "jain food, gluten free"
orders were refused because the model labelled the same text `order` on one call and `unknown` on another. We did not
retry or prompt our way out: the schema became nullable with nulls dropped to defaults, a rejected generation is
re-validated locally without a second request, and "food or a meal + a diet, allergy or budget rule" is an order
request by rule. Re-runs: 12/12 with no fallback, and the jain cases 5/5. Today, the official MCP Inspector exposed
a third: `cancel_order` could never succeed live because the accelerated simulator closed the window in 6 s; the
window is now 120 s of real time.

## Change list (27 Dec pass)

**Modified:** `.env.example`, `DECISIONS.md` (31–34), `backend/app/api/commerce.py` (live-tracking SSE),
`backend/app/config/settings.py` (`cancel_window_seconds`), `backend/app/genie/agent.py` (usual),
`backend/app/genie/routes.py` (`/api/genie/usual`, memory wiring), `backend/app/genie/templates.py`,
`backend/app/orders/lifecycle.py` (cancel window, `status_events`), `frontend/src/App.tsx`, `frontend/src/api.ts`,
`frontend/src/styles.css`, README.md, docs (DEPLOYMENT, DEPLOYMENT_VERIFICATION, FINAL_AUDIT, TESTING), regenerated
FakeLLM eval results.

**Added:** `backend/app/genie/memory.py`, `frontend/src/voice.ts`, `eval/hidden_mcp.py`, `eval/concurrency.py`,
`scripts/inspector_check.ps1`, tests (`tests/unit/test_lifecycle_schedule.py`, `tests/unit/test_memory.py`,
`tests/agent/test_memory_and_live.py`), docs (REQUIREMENTS_TRACEABILITY, CONFLICT_REGISTER, SECURITY_AUDIT,
PERFORMANCE_REPORT, ADVERSARIAL_EVALUATION, this file), results (`hidden-mcp-local.*`, `concurrency-local.json`,
`runs/hidden-mcp-live-before-cancel-fix.*`).

**Removed:** none. **Database migrations:** none. **Dependencies:** none added (the Inspector runs through `npx`).
**Environment variables:** `CANCEL_WINDOW_SECONDS` (optional, default 120).

**Tests:** 305 passed, 0 failed, 0 skipped (`.\scripts\test.ps1`; unit 222, integration 31, protocol 12, agent 23,
security 17). Ruff clean on `app`, `tests`, `eval`. Web app: `npm run build` (tsc strict) passes.

**Commands:**

```powershell
.\scripts\test.ps1                                            # full suite (TEST_DATABASE_URL set)
.\scripts\inspector_check.ps1 -BaseUrl <url>                  # official MCP Inspector, all 8 tools
python eval\hidden_mcp.py --base-url <url>                    # 15 hidden-test simulations
python eval\concurrency.py --base-url <url>                   # duplicate placement + load
python eval\runner.py --base-url <url>                        # 40 official intents
python eval\adversarial.py --base-url <url>                   # 14 adversarial chat scenarios
```

**Rollback:** docs/DEPLOYMENT.md § Rollback (redeploy the previous Railway deployment; no migration to undo).
