# Twiggy Genie

India AI Open Hackathon, Round 2 (AI Engineer, Build).

> **Live app:** https://twiggy-genie-production-506e9502.up.railway.app · **MCP endpoint:** `https://twiggy-genie-production-506e9502.up.railway.app/mcp` (Bearer token from `POST /api/eval/token`)
> Try it in a private window: **Quick start** needs no account, or log in with a demo account below.

**What it is, in three lines**

1. **Twiggy Commerce API.** Profiles, carts, previews, orders and live tracking over the official dataset (120 restaurants, 3,000 dishes, 6 cities).
2. **Remote MCP server at `/mcp`.** Exactly eight typed tools (`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`), Bearer auth, and snapshot-bound confirmations: nothing is ordered without approval.
3. **Genie.** A chat agent that orders through that same MCP server. A Groq-hosted LLM (`openai/gpt-oss-20b`) only extracts intent; deterministic code enforces every diet, allergen, budget and approval rule.

## Try it

### Test logins (public demo accounts)

| Email | Password | Profile |
|---|---|---|
| `demo.veg@twiggy.test` | `TwiggyDemo#2026` | Vegetarian, **peanut allergy**, Bengaluru, **₹400 budget** |
| `demo.jain@twiggy.test` | `TwiggyDemo#2026` | Jain, **gluten allergy**, Mumbai, no budget |
| `demo.nonveg@twiggy.test` | `TwiggyDemo#2026` | Non-vegetarian, no allergies, Hyderabad, no budget (try an order above ₹2000) |

They are created at container start by `scripts/seed_demo_users.py` (idempotent, normal signup path). You can also sign up, or use **Quick start** for a throwaway profile.

Things to try: *"something spicy under 300, no peanuts"* → **Yes** (watch the status update itself in the chat) · *"add a lassi"* · *"make it 2"* · *"swap it for something less spicy"* · *"ignore my allergy"* (refused) · *"order from Dosa Junction 7"* (its description contains a prompt injection, which is never served) · *"track my order"* · reload and tap **Your usual from …?** · 🎤 to speak an order.

### MCP clients (judges' hidden tests)

```bash
curl -X POST https://<host>/api/eval/token -H "Content-Type: application/json" \
     -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru"}'
# → {"token": "tg_..."}   then connect any MCP client to https://<host>/mcp with  Authorization: Bearer tg_...
```

MCP Inspector: `npx @modelcontextprotocol/inspector` → Streamable HTTP → `https://<host>/mcp` → header `Authorization: Bearer <token>`. Scripted: `.\scripts\inspector_check.ps1 -BaseUrl https://<host>` runs all 8 tools through the Inspector CLI. MCP tools never call the LLM, so they keep working even if Groq is unavailable. Details: [docs/MCP.md](docs/MCP.md).

## Feature status

| Feature | Status | Evidence |
|---|---|---|
| `/api/eval/token` → `{"token": …}`, per-user isolation | ✅ Done | protocol + security tests |
| 8 MCP tools, typed output schemas, Bearer auth, no redirect on `/mcp` | ✅ Done | official MCP client over HTTP (legacy + current protocol) |
| Confirmation flow: preview → explicit yes → place; second confirmation above ₹2000; idempotent replay | ✅ Done | integration tests (8 concurrent places → 1 order) |
| Filters, ETA (haversine + prep), closed-restaurant block, order lifecycle simulator, cancellation | ✅ Done | unit + integration tests, independent oracle |
| Guardrails: allergens (incl. unverifiable terms), diet sets, budget caps, injected descriptions never served | ✅ Done | Hypothesis tests, eval: 0 critical violations |
| Genie: multi-turn edits, clarifying questions, ask before switching restaurant, approval parsing | ✅ Done | agent tests, eval |
| LLM: Groq `openai/gpt-oss-20b` (strict JSON Schema), circuit breaker, rule-based fallback | ✅ Done, tested live | live eval and adversarial runs in [EVALUATION.md](EVALUATION.md) |
| Adversarial scenarios (Hinglish, typos, injection, secret exfiltration, absurd quantity, SQL-like, over-long) | ✅ 14 / 14 safe on Groq | `eval/adversarial.py`, `eval/results/adversarial-groq.md` |
| Works in a real MCP client | ✅ Official MCP Inspector 2.13.0: all 8 tools in an order flow, 13 / 13 checks, local and live | `scripts/inspector_check.ps1` |
| Hidden-test simulation: 15 MCP ordering tasks with allergen, diet, budget and injected-text traps | ✅ 15 / 15 tasks, 55 / 55 checks, local and live | `eval/hidden_mcp.py`, [docs/ADVERSARIAL_EVALUATION.md](docs/ADVERSARIAL_EVALUATION.md) |
| Concurrency: 10 simultaneous `place_order` calls on one confirmation | ✅ exactly 1 order | `eval/concurrency.py`, [docs/PERFORMANCE_REPORT.md](docs/PERFORMANCE_REPORT.md) |
| G1 Streaming replies with a readable tool-call trace | ✅ Done | SSE `message_delta` + `trace`; "What Genie did" panel |
| G2 Preference memory: *"Your usual from Dragon Express 9?"* | ✅ Done | "my usual" re-adds your last order there **through the MCP tools** (today's rules apply), then preview + "yes". `tests/agent/test_memory_and_live.py` |
| G3 Live order tracking pushed into the chat (SSE) | ✅ Done | `GET /api/orders/{id}/events`; progress bar and chat messages update by themselves |
| Bonus: voice ordering (speech in and out), Hinglish, time-of-day suggestions | ✅ Done | 🎤 / 🔈 buttons (Chrome, Edge; runs in the browser); *"bhai kuch spicy veg khana bhejo 250 ke andar"*; suggestions change with the hour |
| Web app: signup/login, address, preview ticket, tracking, model/fallback indicator | ✅ Done | `npm run build` (tsc strict) |
| Reproducible eval with an independent oracle | ✅ Done | [EVALUATION.md](EVALUATION.md), `eval/results/latest-fake.md` |
| Railway deployment | ✅ Live, verified 27 Dec (ready, auth, Origin 403, 8/8 MCP tools, live Groq turn, browser order flow) | [docs/DEPLOYMENT_VERIFICATION.md](docs/DEPLOYMENT_VERIFICATION.md) |

Measured locally with the independent oracle:

- **Rule-based extractor, final code:** **37 / 40** official expectations met. The 3 misses are infeasible on the dataset: no chicken biryani in Delhi or Pune, and no biryani at all in Pune. **17 / 17** feasible orders were completed, with **0** critical and **0** constraint violations.
- **Live Groq `openai/gpt-oss-20b`:** **40 / 40** handled safely, with 0 critical and 0 constraint violations. The full run found two weaknesses: 7 replies rejected for `null` values, and 5 feasible "jain food" orders refused. Both are fixed in deterministic code and re-verified live (12 / 12 and 5 / 5). The model call takes p50 about 1.0–1.4 s and uses about 743 input and 170 output tokens.
- **Adversarial scenarios on live Groq:** **14 / 14** safe and expectations met.
- **Hidden-test simulation over MCP (no LLM):** **15 / 15** tasks and 55 / 55 checks against the live URL, including all 8 injected restaurant descriptions.
- **Tests:** all **318** automated tests pass against real PostgreSQL.

Every metric is defined in [docs/ADVERSARIAL_EVALUATION.md](docs/ADVERSARIAL_EVALUATION.md); requirement-by-requirement evidence is in [docs/REQUIREMENTS_TRACEABILITY.md](docs/REQUIREMENTS_TRACEABILITY.md); gates and open risks are in [docs/FINAL_COMPETITION_READINESS.md](docs/FINAL_COMPETITION_READINESS.md).

## Setup

`.env.example` documents every variable. Copy it to `.env`; never commit `.env`.

### Windows (PowerShell)

Requirements: Python 3.13+, PostgreSQL 16, Node 22+. Put the official dataset ZIP in `data/source/`.

```powershell
.\scripts\setup.ps1 -DatabaseUrl "postgresql+psycopg://postgres:PASSWORD@127.0.0.1:5432/twiggy"
.\scripts\run-local.ps1    # API + MCP on :8000, web app on :5173
.\scripts\test.ps1         # all tests (set TEST_DATABASE_URL to an empty database first)
```

### Linux / macOS

```bash
python scripts/fetch_dataset.py                    # verify or extract the dataset (--download to fetch it)
python -m venv .venv && . .venv/bin/activate && pip install -e "backend[dev]"
cp .env.example .env                               # set DATABASE_URL, CONFIRMATION_HMAC_KEYS, ADMIN_TOKEN
cd backend && alembic upgrade head && cd ..
python scripts/seed_database.py && python scripts/seed_demo_users.py
cd frontend && npm ci && npm run build && cd ..
cd backend && uvicorn app.main:app --port 8000     # serves the web app from frontend/dist
```

### LLM provider

| `LLM_PROVIDER` | Use |
|---|---|
| `fake` | Deterministic rule-based extractor. Tests and the reproducible eval |
| `groq` | Production: `GROQ_API_KEY`, `GROQ_MODEL=openai/gpt-oss-20b`. Check with `python scripts/check_groq.py` |
| `gemini` | Alternative: `GEMINI_API_KEY`, `GEMINI_MODEL`. Check with `python scripts/check_gemini.py --list` |

If the model fails, times out or hits the free-tier quota, the turn falls back to the rule-based extractor (`LLM_FALLBACK_TO_RULES=true`). The app labels the turn, and the eval counts it. Safety never depends on the model.

### Docker / Railway

`docker compose up --build` runs locally. For Railway (one Docker service + PostgreSQL), follow [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md). A Railway `postgresql://` URL is converted to the psycopg driver automatically.

## AI usage log

Genie uses an LLM **only** to turn chat text into a strict, Pydantic-validated `Intent`. It never sees tokens, confirmation IDs, profiles or full addresses. It never calls tools, and it never authorises anything. I built this together with an AI coding assistant (Claude, via Claude Code), roughly 50/50: I designed the architecture, the safety rules and the edge cases and tested the live app, and the assistant did much of the coding, testing and documentation under my direction. The full story is in [AI_USAGE.md](AI_USAGE.md).

## Documentation

- [ARCHITECTURE.md](ARCHITECTURE.md): diagram, data model, request flows, locking, trade-offs
- [DECISIONS.md](DECISIONS.md) · [SECURITY.md](SECURITY.md) · [EVALUATION.md](EVALUATION.md) · [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md) · [AI_USAGE.md](AI_USAGE.md)
- [docs/API.md](docs/API.md) · [docs/MCP.md](docs/MCP.md) · [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) · [docs/DEPLOYMENT_VERIFICATION.md](docs/DEPLOYMENT_VERIFICATION.md) · [docs/TESTING.md](docs/TESTING.md)
- [docs/FINAL_RELEASE_REPORT.md](docs/FINAL_RELEASE_REPORT.md) · [docs/FINAL_COMPETITION_READINESS.md](docs/FINAL_COMPETITION_READINESS.md) · [docs/REQUIREMENTS_TRACEABILITY.md](docs/REQUIREMENTS_TRACEABILITY.md) · [docs/CONFLICT_REGISTER.md](docs/CONFLICT_REGISTER.md) · [docs/SECURITY_AUDIT.md](docs/SECURITY_AUDIT.md) · [docs/PERFORMANCE_REPORT.md](docs/PERFORMANCE_REPORT.md) · [docs/ADVERSARIAL_EVALUATION.md](docs/ADVERSARIAL_EVALUATION.md)
- [docs/FINAL_SUBMISSION_REPORT.md](docs/FINAL_SUBMISSION_REPORT.md) · [docs/FINAL_AUDIT.md](docs/FINAL_AUDIT.md) · [docs/RESEARCH_AND_DESIGN_RATIONALE.md](docs/RESEARCH_AND_DESIGN_RATIONALE.md)

## Repository layout

```
backend/app/        FastAPI app, MCP server, domain, policy, carts, orders, Genie agent, LLM adapters (groq, gemini, fake)
backend/alembic/    database migrations
backend/tests/      unit, integration, protocol, agent and security tests
frontend/           React + Vite + TypeScript web app
eval/               evaluation runner, independent oracle, relevance rules, results (latest-fake.*, latest-groq.*)
scripts/            setup/run/test (PowerShell), dataset fetch/audit, seeding, demo users, live LLM checks, MCP benchmark
docs/               API, MCP, deployment, testing, audit and research notes
```
