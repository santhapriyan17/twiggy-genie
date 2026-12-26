# Implementation status

Environment: Windows 11, Python 3.14.0, PostgreSQL 16 (local install), Node 24.11.1, `mcp` SDK 2.4.1, `groq` SDK 1.7.0. Last updated 26 Dec 2026. **Not deployed yet.**

## Verified (executed successfully)

| Item | Evidence |
|---|---|
| Full test suite | **238 passed** in one run (`scripts/test.ps1`) against real PostgreSQL: unit, integration, MCP protocol, agent, security |
| Unit tests | 162: the 141 existing tests plus 21 Groq/settings tests (mocked SDK: valid intent, null optional fields, invalid enum/bounds/extra field, non-JSON, empty and missing response, 401, 429 never retried with retry-after, timeout bound, network retry, unknown model, strict→JSON-object downgrade, fallback labelling, token accounting, strict-schema shape, DB URL normalisation in 3 forms, provider validation, loopback host) |
| Lint | `ruff check app tests ../scripts ../eval`: all checks passed |
| Fresh migration and seed | `alembic upgrade head` (0001 + 0002) on an empty database; 120 restaurants, 3,000 dishes; `verify_seed.py` all OK |
| Demo logins | `scripts/seed_demo_users.py` creates the 3 README accounts through normal signup; a second run creates none (idempotent); allergens stored as tracked |
| Session lease | Pool of 2 connections, 8 concurrent slow turns, no long "idle in transaction"; concurrent messages on one session; expired-lease recovery |
| Evaluation (FakeLLM) | 40 official intents + 5b: 37/40 expectations, 17/17 feasible orders, 40/40 safe, 0 critical / 0 constraint / 0 accuracy findings (`eval/results/latest-fake.md`) |
| Web app | `npm run build` (tsc strict) with the model/fallback indicator |
| Gemini (alternative) | `scripts/check_gemini.py --model gemini-3.5-flash-lite`: valid intent, about 5 s (one live request; no Gemini eval) |
| MCP latency (local) | `scripts/benchmark_mcp.py --rounds 20`: medians 5.6–14.3 ms per tool |

## Not run yet (needs the team's accounts)

| Item | Exact action |
|---|---|
| Groq live check | Put `GROQ_API_KEY` in `.env`, run `python scripts/check_groq.py` |
| Groq live eval | Start the server with `LLM_PROVIDER=groq`, run `python eval/runner.py`; results go to `eval/results/latest-groq.md` |
| Docker image build | `docker build -t twiggy-genie .` (Docker is not installed here; Railway builds the image itself) |
| Railway deployment + live checks | docs/DEPLOYMENT.md, then the 10 checks in docs/DEPLOYMENT_VERIFICATION.md |
| Public GitHub repository | Create it (after the 21 Dec unlock), commit, push |

## Known gaps

- No time-of-day availability: `open_hours` has no timezone or semantics in the dataset, so `is_open` is authoritative.
- The rate limiter and the Groq circuit breaker are per process. One Railway service runs one process, so they don't need a shared store.
- Genie handles one cart and one restaurant at a time; it asks before switching restaurants.
- FakeLLM is tuned on the public intents and the brief's examples. It is a reproducible baseline, not a claim about LLM quality.
- Earlier Linux results (old oracle) are kept under `eval/results/runs/legacy-linux-*` for provenance only.
