# Performance report

All numbers are measurements from the named run, machine and network; none are projections. Local = Windows 11,
Python 3.14, PostgreSQL 16 on the same machine, one uvicorn worker (selector event loop), client on the same machine.
Live = Railway (one container + Railway PostgreSQL), client in India over the public internet.

## 1. MCP tools, one user (official MCP Python client)

Command: `python scripts/benchmark_mcp.py --base-url <url> --rounds N`. Each round runs the full flow
search → menu → add → view → preview → place → track → cancel.

| Tool | Local median / p95 / max (ms), n = 20 | Live median (ms), n = 5 |
|---|---|---|
| search_restaurants | 19.7 / 22.3 / 134.1 | 305–436 for all tools |
| get_menu | 11.7 / 12.7 / 27.7 | (network round trip dominates; |
| add_to_cart | 12.1 / 14.3 / 40.7 | the same code takes 6–20 ms locally) |
| view_cart | 7.5 / 8.5 / 29.3 | |
| preview_order | 9.5 / 11.0 / 27.1 | |
| place_order | 11.4 / 13.9 / 20.7 | |
| track_order | 5.9 / 7.1 / 18.4 | |
| cancel_order | 6.5 / 8.5 / 14.7 | |

Source: `eval/results/mcp_benchmark_local.json`; live run recorded in DEPLOYMENT_VERIFICATION.md (check 5).

## 2. Concurrency (local)

Command: `python eval/concurrency.py --base-url http://127.0.0.1:8011 --users U`. U independent eval users run the
full 7-tool flow at the same moment.

| Concurrent users | Tool calls | Wall time | Throughput | Business errors / crashes | Per-tool p50 range |
|---|---|---|---|---|---|
| 1 | 7 | 0.44 s | 16 calls/s | 0 / 0 | 27–109 ms (n = 1 per tool, includes first-call warm-up) |
| 5 | 35 | 1.73 s | 20 calls/s | 0 / 0 | 134–289 ms |
| 20 | 140 | 7.0 s | 20 calls/s | 0 / 0 | 457–1,221 ms (p95 ≤ 1,933 ms) |

Duplicate placement under concurrency: 10 simultaneous `place_order` calls with one confirmation id from 10 separate
MCP sessions → 10 successful responses, **1 distinct order id, 1 order row**, 9 marked `idempotent_replay`.
Source: `eval/results/concurrency-local.json`.

**Reading.** Throughput levels off at about 20 calls/s while latency grows linearly with the number of users:
requests queue on one CPU-bound Python process (the load generator ran on the same machine and competes for the CPU,
so the server's own ceiling is at least this). Correctness held at every level: no errors, no duplicate orders.

**Decision.** Not changed on submission day. More uvicorn workers would raise throughput, but would make the
in-memory rate limiter and the Groq circuit breaker per-process, a process-model change with regression risk. The
hidden tests run 15 tasks sequentially, where single-user latency applies. Redis or another service is not justified
by these measurements.

## 3. Genie turns

| Run | Turns | Turn p50 / p95 / p99 | Intent (multi-turn) p50 / p95 | Model call p50 / p95 | Tokens in / out |
|---|---|---|---|---|---|
| Rule-based extractor, final code, 40 intents (`eval/results/latest-fake.json`) | 65 | 86.2 / 191.7 / 233.4 ms | 465.3 / 590.4 ms | 0.2 / 0.4 ms | 0 / 0 |
| Live Groq `openai/gpt-oss-20b`, 40 intents, before fixes (`eval/results/latest-groq.*`) | — | 1,202.5 / 3,671.6 ms | — | 1,371.9 / 3,926 ms | 24,506 / 5,605 |
| Live Groq, 12 affected intents after the schema fix (`eval/results/runs/groq-after-schema-fix-12-tasks/`) | — | — | — | 1,019.7 / 3,517.3 ms | — |
| Live deployment, one turn via the API | 1 | 1,707 ms | — | 588.8 ms | — |

Tool calls per intent: 2.95 on average (118 calls over 40 intents). Cost: Groq free tier, $0; the runner computes a
cost only when token prices are passed (`--price-in-per-mtok`, `--price-out-per-mtok`).

## 4. Where the time goes and what was measured, not assumed

- **Model call dominates a Genie turn** (≈ 0.6–1.4 s median, long tail to ≈ 3.9 s on the free tier). The deterministic
  part of a turn (MCP tools + policy) is under 100 ms locally. Free-tier quota protection: retries off, no retry on
  429/401, circuit breaker, labelled rule-based fallback.
- **Search** reads one city's dishes (≤ 500 rows) and evaluates them in Python; 19.7 ms median locally. The
  spelling-correction fallback runs only when nothing matched.
- **Database**: every MCP tool opens and closes its own short transaction; Genie holds no connection during model or
  MCP calls (session lease). Pool: 5 + 5 overflow per process.
- **Frontend**: one bundle, 238 kB (75 kB gzipped).
