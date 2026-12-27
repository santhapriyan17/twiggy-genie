# AI usage

## In the product

**Where a model runs:** only in Genie's intent extraction. It maps the user's words to a strict `Intent` schema (`backend/app/genie/intent.py`), and Pydantic validates the result (enums, bounds, no extra fields). Invalid output is never accepted.

**Production provider: Groq, model `openai/gpt-oss-20b`** (`backend/app/llm/groq.py`, official `groq` SDK 1.7.0, async client):
- Strict JSON Schema output (constrained decoding), generated from `Intent.model_json_schema()`. If strict mode is rejected, the adapter switches once to JSON-object mode, still with full Pydantic validation.
- Temperature 0, at most 1,024 completion tokens, `reasoning_effort=low`, reasoning text not returned. No tools are declared.
- Error classes: auth, rate limited, timeout, network, invalid model, invalid output, other provider errors. SDK retries are off. Only timeouts, network errors and 5xx are retried, up to `LLM_MAX_RETRIES`. 429 and auth errors are never retried.
- A circuit breaker pauses Groq after quota exhaustion (for the `retry-after` period, or 60 s) and after auth or unknown-model errors (10 minutes), so a broken key cannot burn the free quota.
- Telemetry for every turn: the provider and model that actually answered, input and output tokens, latency, and on fallback the reason plus the provider that failed. Keys and prompts are never logged.

**Fallback and test model:** FakeLLM (`backend/app/llm/fake.py`), a deterministic rule-based extractor. It answers when the model is unavailable (`LLM_FALLBACK_TO_RULES=true`). Those turns are labelled `fake` in usage events, in the web app and in the eval, and are never reported as Groq. All tests and the reproducible eval use FakeLLM.

**Alternative provider:** Gemini (`backend/app/llm/gemini.py`). It was verified live once with `scripts/check_gemini.py` (`gemini-3.5-flash-lite`, valid intent, about 5 s). There is no Gemini eval run.

**What the model never does:**
- It never decides safety or transactions, and it cannot place, approve or loosen anything. Approval parsing, policy checks, confirmations and every safety-relevant reply are deterministic code and templates.
- It never receives bearer tokens, confirmation IDs, profile data, full delivery addresses or catalogue text. The sanitiser also replaces address fragments and PIN codes that users type.
- It never accesses the database and never executes MCP tools. MCP tools never call it, so direct MCP clients do not depend on Groq being available.

**Evaluation honesty:** FakeLLM results (`eval/results/latest-fake.md`) and live Groq results (`eval/results/latest-groq.md`, a real run on 26 Dec 2026) are separate reports. Free-tier quota is limited (100 requests per day on our account), so fallback turns are counted and reported. The full live run happened before the fixes it prompted. Those fixes were re-verified live on the affected intents, and EVALUATION.md says exactly which numbers come from which run.

## In building the project

I built Twiggy Genie together with an AI coding assistant, Claude (Anthropic), through Claude Code. Honestly, it was close to a 50/50 partnership: I decided what to build and how it should behave, and the assistant did much of the hands-on coding.

**My part.** I designed the overall architecture: one remote MCP server with the eight required tools, the Genie agent sitting on top of those same tools, and every safety rule enforced in code instead of trusting the model. I made the key decisions along the way, such as confirmation IDs tied to the exact cart and usable once, a second "yes" above ₹2,000, the budget as a hard limit, moving from Gemini to Groq's `openai/gpt-oss-20b`, and hosting on Railway with PostgreSQL. I set the priorities (safety and correctness before features), listed the edge cases I wanted covered (allergen traps, injected restaurant descriptions, budget limits, cross-user access, duplicate orders, Hinglish and typos), and insisted that nothing be claimed without a real test against the live deployment. I tested the live app myself and fed back what broke. One example: I noticed a simple "hi" was being refused after an earlier allergy request, which led to the fix that makes the model read only the current message. I also set up GitHub, Railway and the API keys, and decided when to push and deploy.

**The assistant's part.** It wrote most of the code, tests, evaluation scripts and documentation from my direction, ran the test suites and the live checks, traced failures back to their cause, and fixed them with regression tests. It also audited the dataset and drafted documents for me to review.

**How we worked.** I reviewed each step and the results before moving on. I understand how the system fits together and why each design choice was made, and I can walk through the safety rules and the ordering flow. Some low-level implementation details I know at a higher level rather than line by line.

**Ground rules we kept**
- No result is reported unless it was actually run. Anything not run is marked as such, with the exact command.
- The evaluation oracle is independent of the application code (an AST test enforces this) and recomputes everything from the raw dataset.
- No secrets are in the repository. Keys live only in `.env` (git-ignored) or Railway variables.