# Testing

## Layout (`backend/tests`, 318 tests)

| Suite | Count | Needs | Covers |
|---|---|---|---|
| `unit` | 226 | nothing | grounding of model output in the current message (no inherited allergy-override or dish words), lifecycle schedule (real-time cancel window at any time scale), "usual" phrase detection, allergen dictionary, diet sets (Hypothesis), ETA, policy rules, approval parser, FakeLLM (incl. out-of-bounds quantity → handled error), sanitiser (incl. address/PIN redaction), confirmation IDs, Gemini adapter (stub client), Groq adapter (mocked SDK: nullable strict schema, nulls take defaults, rejected generation re-validated without a second request, invalid output, 401/429/timeout/network/unknown model, breaker, fallback labelling, tokens), deterministic agent rules found by live runs (food + rule = order, dish-word normalisation incl. "non veg", quantity limit incl. Hinglish budgets), search spelling fallback, DB URL normalisation, provider validation, independent eval oracle (no `app` imports, aliases, diet sets, budget/ETA boundaries, mismatch codes) |
| `integration` | 31 | PostgreSQL | cart rules, confirmations (replay, revoke, stale, expiry), reconfirmation, 8-way concurrent placement, catalogue lock, immutable snapshots, cancellation window, user isolation |
| `protocol` | 12 | PostgreSQL + test server | official MCP client over HTTP in legacy and auto modes; exactly 8 tools; every success and error validated against `outputSchema`; 401 / 405 / 403 / 413; no redirect; misspelled query corrected and reported, unrelated query never widened |
| `agent` | 32 | PostgreSQL + test server | follow-ups answered from the cart (a new instruction ends a pending question, "add another one", "what is the final price?", "cancel that", "find a cheaper alternative", ordinals, "Jain-friendly"), preference memory ("my usual" re-orders through the tools, obeys today's profile, needs "yes", ignores cancelled orders), live tracking SSE (pushes changes, private), Genie over SSE: approval gating, refusal, clarification, approve-with-change, two-step high value, loosening refused, injection, privacy, confirmation-ID redaction, multi-item append, ask before replacing the cart, session lease (concurrent turns, expired lease, pool of 2 with slow LLM and no idle-in-transaction) |
| `security` | 17 | PostgreSQL + test server | auth on every REST route, admin token, hashed secrets, explicit profile confirm, cross-user access, raw descriptions, error leakage, mass-assignment |

## Running

Windows PowerShell:

```powershell
$env:TEST_DATABASE_URL = "postgresql+psycopg://USER:PASSWORD@127.0.0.1:5432/twiggy_test"
.\scripts\test.ps1              # everything
.\scripts\test.ps1 -UnitOnly    # no database needed
```

Linux / macOS:

```bash
# an empty, disposable database; the suite drops and recreates its schema
createdb twiggy_test
export TEST_DATABASE_URL=postgresql+psycopg://USER:PASSWORD@127.0.0.1:5432/twiggy_test
export TWIGGY_DATA_DIR=$PWD/data/source/original      # optional; this is the default
cd backend
pytest tests -q
ruff check app tests ../scripts ../eval
```

The session fixture runs `alembic downgrade base` and `upgrade head`, seeds the dataset, and starts uvicorn on `TEST_PORT` (default 8765) with test-only secrets, `LLM_PROVIDER=fake` and the selector event loop. The pool test starts a second server on port 8766 with `DB_POOL_SIZE=2` and `FAKE_LLM_DELAY_MS=1500`.

No PostgreSQL install? The final round used portable PostgreSQL 16.2 binaries from the `pgserver` pip package (`initdb`, `pg_ctl start`, `createdb`), in a separate venv.

## Last run

27 Dec 2026, Windows 11, Python 3.14.0, PostgreSQL 16 (local install): **318 passed** in 77 s (one invocation of `scripts/test.ps1`). `ruff check`: all checks passed.

Live provider checks are deliberately not part of the suite (they need keys and spend quota): `scripts/check_groq.py`, `scripts/check_gemini.py`, and the live runs of `eval/runner.py` and `eval/adversarial.py` (results in [EVALUATION.md](../EVALUATION.md)). Every unit test added after the live runs names the live observation it pins down.

## Evaluation and benchmark

See EVALUATION.md (`eval/runner.py`) and `scripts/benchmark_mcp.py`.
