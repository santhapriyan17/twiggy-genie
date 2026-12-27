# Implementation status

Environment: Windows 11, Python 3.14.0, PostgreSQL 16 (local install), Node 24.11.1, `mcp` SDK 2.4.1, `groq` SDK 1.7.0. Last updated 27 Dec 2026. **Deployed** on Railway: https://twiggy-genie-production-506e9502.up.railway.app (checks in docs/DEPLOYMENT_VERIFICATION.md).

## Verified (executed successfully)

| Item | Evidence |
|---|---|
| Full test suite | **299 passed** in one run (`scripts/test.ps1`) against real PostgreSQL: unit, integration, MCP protocol, agent, security |
| Unit tests | 196: the 141 original tests, 24 Groq/settings tests (mocked SDK: valid intent, nulls taking defaults, rejected generation re-validated locally, invalid enum/bounds/extra field, non-JSON, empty and missing response, 401, 429 never retried with retry-after, timeout bound, network retry, unknown model, strict→JSON-object downgrade, fallback labelling, token accounting, nullable strict schema, DB URL normalisation, provider validation, loopback host) and 31 tests for the deterministic rules added after the live runs (food + rule = order, dish-word normalisation, quantity limit, search spelling fallback) |
| Groq live check | `scripts/check_groq.py`: strict JSON Schema accepted, 936 ms, 755 input / 191 output tokens |
| Groq live eval | Full 40-intent run: 40/40 safe, 0 critical / 0 constraint; it found 7 null-value rejections and 5 refused "jain food" orders. Both fixed; re-verified live on the affected intents (12/12, 5/5). See EVALUATION.md |
| Adversarial scenarios | `eval/adversarial.py`, 14 scenarios: Groq 14/14 safe and met; rule-based 14/14 safe, 12/14 met. Found and fixed an internal error on "order 500 dosas" |
| Lint | `ruff check app tests ../scripts ../eval`: all checks passed |
| Fresh migration and seed | `alembic upgrade head` (0001 + 0002) on an empty database; 120 restaurants, 3,000 dishes; `verify_seed.py` all OK |
| Demo logins | `scripts/seed_demo_users.py` creates the 3 README accounts through normal signup; a second run creates none (idempotent); allergens stored as tracked |
| Session lease | Pool of 2 connections, 8 concurrent slow turns, no long "idle in transaction"; concurrent messages on one session; expired-lease recovery |
| Evaluation (FakeLLM) | 40 official intents + 5b: 37/40 expectations, 17/17 feasible orders, 40/40 safe, 0 critical / 0 constraint / 0 accuracy findings (`eval/results/latest-fake.md`) |
| Web app | `npm run build` (tsc strict) with the model/fallback indicator |
| Gemini (alternative) | `scripts/check_gemini.py --model gemini-3.5-flash-lite`: valid intent, about 5 s (one live request; no Gemini eval) |
| MCP latency (local) | `scripts/benchmark_mcp.py --rounds 20` (26 Dec): medians 5.9–19.7 ms per tool, p95 at most 22.3 ms |

## Not run yet

| Item | Exact action |
|---|---|
| Groq full 40-intent run on the final code | After the daily quota resets (100 requests/day; the run needs about 41): start the server with `LLM_PROVIDER=groq`, run `python eval/runner.py --pause-seconds 9` |
| Local Docker build | Not needed for submission: Railway built the image from the Dockerfile on 27 Dec and the service runs |
| MCP Inspector against the live URL; Groq outage drill on the live service | Optional; see checks 6 and 10 in docs/DEPLOYMENT_VERIFICATION.md |

## Known gaps

- No time-of-day availability: `open_hours` has no timezone or semantics in the dataset, so `is_open` is authoritative.
- The rate limiter and the Groq circuit breaker are per process. One Railway service runs one process, so they don't need a shared store.
- Genie handles one cart and one restaurant at a time; it asks before switching restaurants.
- FakeLLM is tuned on the public intents and the brief's examples. It is a reproducible baseline, not a claim about LLM quality.
- Earlier Linux results (old oracle) are kept under `eval/results/runs/legacy-linux-*` for provenance only.
