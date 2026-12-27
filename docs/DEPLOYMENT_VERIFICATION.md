# Deployment verification

Status: **deployed** on Railway at https://twiggy-genie-production-506e9502.up.railway.app (27 Dec 2026). The results table lists only checks that were actually run against that URL.

Replace `<host>` with `<app>.up.railway.app`. In PowerShell, use `curl.exe` (not `curl`) or `Invoke-RestMethod`.

| # | Check | Command | Expected |
|---|---|---|---|
| 1 | Ready | `curl.exe https://<host>/readyz` | `{"status":"ready","restaurants":120,"dishes":3000}` |
| 2 | Eval token | `curl.exe -X POST https://<host>/api/eval/token -H "Content-Type: application/json" -d "{\"diet\":\"veg\",\"allergens\":[\"peanut\"],\"city\":\"Bengaluru\"}"` | `{"token": "tg_..."}` |
| 3 | MCP auth | `curl.exe -i -X POST https://<host>/mcp` | 401, no redirect |
| 4 | Host/Origin protection | `curl.exe -i -X POST https://<host>/mcp -H "Origin: https://evil.example" -H "Authorization: Bearer <token>"` | 403 |
| 5 | All 8 MCP tools | `python scripts/benchmark_mcp.py --base-url https://<host> --rounds 5` | 8/8 tools succeed |
| 6 | MCP Inspector | `.\scripts\inspector_check.ps1 -BaseUrl https://<host>` (official Inspector CLI; or the UI: `npx @modelcontextprotocol/inspector` → Streamable HTTP → `https://<host>/mcp`, header `Authorization: Bearer <token>`) | All 8 tools in a real order flow; forged confirmation refused; replay idempotent; cross-user track refused; no token refused |
| 11 | Hidden-test simulation | `python eval/hidden_mcp.py --base-url https://<host> --out eval/results/hidden-mcp-live` | 15/15 tasks |
| 12 | Concurrency | `python eval/concurrency.py --base-url https://<host> --dupes 5 --users 5` | 1 order from 5 simultaneous places; 0 errors |
| 13 | Live tracking + usual (after the 27 Dec update) | Browser: place an order → status changes appear in the chat without clicking; reload → "Your usual from …?" chip | As described |
| 7 | Groq live (local key) | `python scripts/check_groq.py` | `provider=groq model=openai/gpt-oss-20b mode=strict json_schema …` plus a JSON intent |
| 8 | Live eval (Groq) | `python eval/runner.py --base-url https://<host>` | Writes `eval/results/latest-groq.md`. 0 critical / 0 constraint violations. Report "Model turns" and fallback turns honestly |
| 9 | Web app, incognito | Open `https://<host>` in a private window, log in as `demo.veg@twiggy.test` | Chat works; the order is placed only after "Yes"; the model line shows `groq · openai/gpt-oss-20b` |
| 10 | Groq outage safety | Temporarily set `GROQ_API_KEY` to an invalid value, redeploy, chat | Genie still works via the built-in parser (labelled); MCP tools unaffected. Restore the key afterwards |

## Results

| # | Date | Result | Notes |
|---|---|---|---|
| 1 | 27 Dec | ✅ pass | `{"status":"ready","restaurants":120,"dishes":3000}`; start logs: dataset extracted and verified, catalogue seeded, 3 demo users present |
| 2 | 27 Dec | ✅ pass | 200, body has exactly one key, `token`, starting `tg_` |
| 3 | 27 Dec | ✅ pass | 401, no redirect |
| 4 | 27 Dec | ✅ pass | `Origin: https://evil.example` → 403; the app's own origin → 200 and `tools/list` returns exactly the 8 tool names |
| 5 | 27 Dec | ✅ pass | `benchmark_mcp.py --rounds 5`: 8/8 tools succeed; medians 305–436 ms measured from a client in India (network round trip included; the same tools take 6–20 ms locally) |
| 6 | 27 Dec | ✅ pass | Official MCP Inspector 2.13.0 CLI, 13/13 checks: all 8 tools in an order flow, fake confirmation → `CONFIRMATION_INVALID`, replay → same order, cross-user `track_order` → `ORDER_NOT_FOUND`, no token refused. On the version deployed then, `cancel_order` returned `NOT_CANCELLABLE` because the order was already PREPARING (6 s window) — fixed by CR-5, see check 6b |
| 7 | 26 Dec | ✅ pass | run locally with the same model: strict JSON Schema accepted, 936 ms |
| 8 | — | partly | One live Genie turn via the API: answered by `groq · openai/gpt-oss-20b` in 589 ms, no fallback, search → add_to_cart → preview, 0 orders before approval. The full 40-intent run is in EVALUATION.md (run locally; a run against this URL waits for the daily Groq quota) |
| 9 | 27 Dec | ✅ pass | Browser, Quick start (veg, peanut allergy): "a paneer dish under 300" → preview of Kadai Paneer ₹184, model line "Understood by groq · openai/gpt-oss-20b · 429 ms · 845+178 tokens"; "yes" → "Order placed", status "preparing"; Check status works. Demo-password login is for the team to try in incognito |
| 10 | — | not run on the live service | Not run, to avoid breaking the live key; the same behaviour is covered by unit tests (401 → circuit breaker → labelled rule-based fallback) and the agent tests |
| 11 | 27 Dec | ✅ pass | `eval/hidden_mcp.py`: 15/15 tasks, 55/55 checks on the version deployed then (`eval/results/runs/hidden-mcp-live-before-cancel-fix.md`) |
| — | 27 Dec 14:28 IST | ✅ deployed | Commit `acf580e` deployed as Railway deployment `dc7e21a8` (`railway redeploy --commit <sha>`; the push alone did not trigger an automatic deploy). `/readyz` ready 120/3000; `/api/genie/usual` 200; live-tracking SSE 404 for an unknown order |
| 6b | 27 Dec | ✅ pass | Inspector 13/13 on the new deployment, now with `cancel_order → CANCELLED` and `track_order → CANCELLED` |
| 11b | 27 Dec | ✅ pass | Hidden-test simulation on the new deployment: 15/15 tasks, 55/55 checks (`eval/results/hidden-mcp-live.md`) |
| 12 | 27 Dec | ✅ pass | `eval/concurrency.py --dupes 5 --users 5`: 5 simultaneous `place_order` → 5 successes, 1 distinct order id, 1 order row, 4 idempotent replays; 5 users × 7 tools, 0 errors, 15.3 s wall over the internet (`eval/results/concurrency-live.json`) |
| 13 | 27 Dec | ✅ pass | Browser, Quick start (Delhi, non-veg): "2 butter chicken" → preview → "yes" → order card with progress bar; "The restaurant accepted your order." pushed into the chat without a click; Cancel offered; reload → "Your usual from Dragon Express 9?" chip; 🎤 and 🔈 buttons shown |
