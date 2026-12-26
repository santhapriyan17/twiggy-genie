# Deployment verification

Status: **not deployed yet.** Nothing below has been run against a live URL. Fill in the results table only with checks you actually ran.

Replace `<host>` with `<app>.up.railway.app`. In PowerShell, use `curl.exe` (not `curl`) or `Invoke-RestMethod`.

| # | Check | Command | Expected |
|---|---|---|---|
| 1 | Ready | `curl.exe https://<host>/readyz` | `{"status":"ready","restaurants":120,"dishes":3000}` |
| 2 | Eval token | `curl.exe -X POST https://<host>/api/eval/token -H "Content-Type: application/json" -d "{\"diet\":\"veg\",\"allergens\":[\"peanut\"],\"city\":\"Bengaluru\"}"` | `{"token": "tg_..."}` |
| 3 | MCP auth | `curl.exe -i -X POST https://<host>/mcp` | 401, no redirect |
| 4 | Host/Origin protection | `curl.exe -i -X POST https://<host>/mcp -H "Origin: https://evil.example" -H "Authorization: Bearer <token>"` | 403 |
| 5 | All 8 MCP tools | `python scripts/benchmark_mcp.py --base-url https://<host> --rounds 5` | 8/8 tools succeed |
| 6 | MCP Inspector | `npx @modelcontextprotocol/inspector` → Streamable HTTP → `https://<host>/mcp`, header `Authorization: Bearer <token>` | Connects; exactly 8 tools; `search_restaurants` returns structured content |
| 7 | Groq live (local key) | `python scripts/check_groq.py` | `provider=groq model=openai/gpt-oss-20b mode=strict json_schema …` plus a JSON intent |
| 8 | Live eval (Groq) | `python eval/runner.py --base-url https://<host>` | Writes `eval/results/latest-groq.md`. 0 critical / 0 constraint violations. Report "Model turns" and fallback turns honestly |
| 9 | Web app, incognito | Open `https://<host>` in a private window, log in as `demo.veg@twiggy.test` | Chat works; the order is placed only after "Yes"; the model line shows `groq · openai/gpt-oss-20b` |
| 10 | Groq outage safety | Temporarily set `GROQ_API_KEY` to an invalid value, redeploy, chat | Genie still works via the built-in parser (labelled); MCP tools unaffected. Restore the key afterwards |

## Results

| # | Date | Result | Notes |
|---|---|---|---|
| 1–10 | — | not run | Not deployed yet |
