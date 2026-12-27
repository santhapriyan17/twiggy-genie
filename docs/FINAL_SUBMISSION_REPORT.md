# Final submission report

Last updated 27 Dec 2026. Environment: Windows 11, Python 3.14.0, PostgreSQL 16, Node 24.11.1, `mcp` 2.4.1, `groq` 1.7.0. An item is marked done only if it was executed. Details are in [IMPLEMENTATION_STATUS.md](../IMPLEMENTATION_STATUS.md).

## "What you built, in 3 lines" (submission form, ≤ 600 characters)

```
Twiggy Genie: a food-ordering agent plus a remote MCP server (/mcp, 8 typed tools) over the official 120-restaurant dataset; it orders only after you approve the exact preview, and allergen, diet, budget and injected-menu traps are blocked by deterministic code, not the model.
Built with FastAPI, PostgreSQL and the official MCP SDK; Groq gpt-oss-20b only extracts intent. Verified live: 8/8 tools in MCP Inspector, 15/15 simulated hidden tasks; 40/40 intents safe; 299 tests.
Also: live order tracking in chat, "your usual" memory, voice and Hinglish ordering.
```

562 characters including line breaks. The "Verified live" numbers hold for the version deployed on 27 Dec morning;
the "Also" features are verified locally and go live with the next push (see FINAL_COMPETITION_READINESS.md).

## Against the official evaluation checklist

| Area (points) | What we deliver | Evidence |
|---|---|---|
| Auth and data model (10) | Hashed tokens (SHA-256), Argon2id passwords, every query scoped by user id, strict request models, versioned profiles/carts/catalogue, immutable order snapshots | security + integration tests; ARCHITECTURE.md data model |
| Commerce API (15) | Diet/allergen/city/price/ETA filters, haversine + prep ETA, closed restaurants blocked at add/preview/place, lifecycle simulator, cancellation window | unit + integration tests; oracle recomputes ETA and prices with 0 mismatches |
| MCP server (20) | Exactly 8 tools at exactly `/mcp`, typed `outputSchema` envelopes, Bearer auth, snapshot-bound confirmations, ₹2000 reconfirmation, idempotent replay | official MCP client over HTTP; **official MCP Inspector 13/13 on the live URL**; hidden-test simulation 15/15 live |
| Agent quality (20) | Multi-turn edits (set/append/swap/remove), clarifying questions, preview ticket, explicit approval parser, ask before switching restaurant; Hinglish, typos and spelling-tolerant search | agent tests; eval 17/17 feasible (rule-based); live Groq fixes re-verified 12/12 and 5/5 |
| Guardrails (15) | Allergen aliases and unverifiable terms, nested diet sets, budget and order caps, raw descriptions never served, tighten-only constraints, deterministic quantity limit | Hypothesis tests; live Groq: 40/40 safe, 0 critical / 0 constraint; adversarial 14/14 safe (injection, secret exfiltration, SQL-like, over-long) |
| Evals (10) | Reproducible runner, independent oracle (no app imports), separate FakeLLM, Groq and adversarial reports, before/after evidence for every fix | EVALUATION.md; `eval/results/latest-{fake,groq}.md`, `adversarial-{fake,groq}.md` |
| Engineering (10) | README, ARCHITECTURE (diagram, data model, trade-offs), 299 tests, ruff clean, Docker + Railway, live on Railway | this repo; docs/DEPLOYMENT_VERIFICATION.md |
| Good to have + Bonus (+30) | G1 streaming + tool trace; G2 "your usual" memory; G3 live tracking pushed into the chat (SSE); voice in/out; Hinglish; time-of-day suggestions | agent tests (`test_memory_and_live.py`), browser checks; REQUIREMENTS_TRACEABILITY.md |

## Production-readiness checklist

| Item | Status |
|---|---|
| 299 tests pass on real PostgreSQL (unit, integration, MCP protocol, agent, security) | ✅ done 27 Dec |
| Groq adapter: mocked tests for valid/invalid output, nulls, rejected-generation re-validation, 401, 429, timeout, network, unknown model, fallback, tokens | ✅ done (24 unit tests) |
| DB URL normalisation (`postgres://`, `postgresql://`, `postgresql+psycopg://`) | ✅ tested |
| `ruff check` | ✅ all checks passed |
| Frontend production build (tsc strict) | ✅ done |
| Fresh migration + dataset seed + `verify_seed.py` | ✅ done |
| Demo logins created idempotently | ✅ done |
| FakeLLM eval: 37/40, 17/17 feasible, 0 critical | ✅ done (`latest-fake.md`) |
| Secret hygiene: `.env` ignored, keys never printed or logged | ✅ checked |
| Groq live check (`scripts/check_groq.py`) | ✅ passed 26 Dec (strict schema accepted, 936 ms) |
| Groq live eval (`latest-groq.md`) | ✅ full run 26 Dec: 40/40 safe; its 2 findings fixed and re-verified live |
| Groq full 40-intent re-run on the final code | ⏳ after the daily quota resets (about 41 requests; 100/day) |
| Adversarial scenarios (`eval/adversarial.py`) | ✅ Groq 14/14 safe and met; rule-based 14/14 safe, 12/14 met |
| Docker image build | ✅ built by Railway from the Dockerfile, 27 Dec |
| Railway deployment + live checks | ✅ live; checks 1–7, 9 and 11 pass, 8 partly (one live Groq turn), 10 not run on the live key (docs/DEPLOYMENT_VERIFICATION.md) |
| Public GitHub repo (created after 21 Dec), no secrets in history | ✅ github.com/santhapriyan17/twiggy-genie, created 26 Dec 18:31 UTC, history scanned |
| Live link works in an incognito window | ✅ fresh browser session, Quick start → preview → "yes" → order placed (27 Dec); demo-password login for the team to try |

## Model benchmark

| Model | Measured | Result |
|---|---|---|
| FakeLLM `fake-rules-v1` | Full eval, 40 intents + 5b | 37/40 expectations, 17/17 feasible, 0 critical; model call < 1 ms |
| Groq `openai/gpt-oss-20b` | Full eval (before fixes) + re-checks + 14 adversarial | 40/40 safe, 0 critical; 12/17 feasible before fixes, affected intents 12/12 and 5/5 after; model call p50 1.0–1.4 s, p95 about 3.5–3.9 s; about 743 in / 170 out tokens per call; $0 (free plan, 100 requests/day) |
| Gemini `gemini-3.5-flash-lite` | One live request (`check_gemini.py`) | Valid intent, about 5 s. No eval run |
| Gemini `gemini-3.5-flash` | Two live requests | Valid intent, 13–17 s |

No accuracy is claimed for any model without an eval run.
