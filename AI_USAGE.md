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

This was a collaboration between me and an AI coding assistant, Claude (Anthropic), used through Claude Code. A fair split is roughly **40% my work and 60% AI-assisted work**.

**What I did**
- Defined the product and the architecture: a remote MCP server with the eight required tools, a Genie agent on top of the same tools, and every safety rule enforced in code rather than in the prompt.
- Made the main design calls: confirmation IDs that are bound to the exact cart and used once, the ₹2,000 second confirmation, the profile budget as a hard limit, Groq `openai/gpt-oss-20b` as the model after trying Gemini, and Railway with PostgreSQL for hosting.
- Set the priorities and the quality bar: correctness and safety first, no result claimed without a real run, and evaluation against the live deployment, not only local mocks.
- Specified the edge cases to cover (allergen traps, injected restaurant descriptions, budget boundaries, cross-user access, duplicate orders, Hinglish and typos) and asked for adversarial and hidden-test style checks.
- Tested the live app myself and reported what broke. For example, I found that a plain "hi" was refused after an earlier allergy request, which led to the fix that grounds the model's output in the current message.
- Set up GitHub, Railway and the API keys myself, and decided when to push and deploy.

**What the AI assistant did**
- Wrote most of the code, the tests, the evaluation harness and the documentation, following my direction.
- Ran the test suites, the live evaluations and the MCP Inspector checks. It diagnosed failures from the raw model output and fixed them with regression tests.
- Audited the dataset and drafted the architecture documents for my review.

**How I worked with it.** I reviewed the design and the results at each step, and I can explain how the system works and why it is built this way. I understand the architecture and the safety rules well; some low-level implementation details I understand at a higher level rather than line by line.

**Rules we followed**
- No result is reported unless it was actually run. Anything not run is marked as such, with the exact command.
- The evaluation oracle is independent of the application code (an AST test enforces this) and recomputes everything from the raw dataset.
- No secrets are in the repository. Keys live only in `.env` (git-ignored) or Railway variables.