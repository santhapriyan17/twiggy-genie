# Research notes and design rationale

A short, time-boxed review (about 30 minutes, 25 Dec 2026) of the sources the directive named. It covers what each
source says and the design choice it supports in this code. Nothing here claims novelty. Model availability and
prices are **not** taken from documentation: they must be checked with a live request (`scripts/check_gemini.py`).

## Sources

1. Model Context Protocol specification, Streamable HTTP transport, revision 2025-11-25:
   https://modelcontextprotocol.io/specification/2025-11-25/basic/transports and its changelog
   https://modelcontextprotocol.io/specification/2025-11-25/changelog. The 2026-07-28 revision
   (https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http) changes the
   transport: it drops protocol-level sessions and SSE resumability.
2. OWASP Top 10 for LLM Applications 2025, in particular LLM01 Prompt Injection and LLM06 Excessive Agency:
   https://genai.owasp.org/llm-top-10/. Secondary summary: https://www.hackerone.com/ai/owasp-top-10-llms-2025.
3. Chen et al., *ACEBench: A Comprehensive Evaluation of LLM Tool Usage*, Findings of EMNLP 2025, pp. 12970–12998,
   https://aclanthology.org/2025.findings-emnlp.697/ (arXiv 2501.12851).
4. He et al., *TRAJECT-Bench: A Trajectory-Aware Benchmark for Evaluating Agentic Tool Use*, arXiv 2510.04550 (ICLR
   2026 poster), https://arxiv.org/abs/2510.04550.
5. PostgreSQL documentation, Explicit Locking: https://www.postgresql.org/docs/current/explicit-locking.html.
   Runtime setting `idle_in_transaction_session_timeout`: https://www.postgresql.org/docs/current/runtime-config-client.html.
6. Google Gen AI SDK and the Gemini models page: https://ai.google.dev/gemini-api/docs/models. Cached copies of
   that page disagree about which models are current, which is one more reason to verify with `models.list` and a
   live call rather than hard-coding an id.

## Findings and the choices they support

**Prompt-based guardrails are not a control (OWASP LLM01, LLM06).** OWASP recommends privilege control on the
model's access to back-end systems, separating external content from user prompts, and keeping the model's
functions and permissions to the minimum. Here the model gets no tools at all (automatic function calling is
disabled). It returns one Pydantic-validated `Intent`. Diet, allergen, budget, ETA, availability and confirmation
rules live in a pure policy engine and in the transaction layer, so they apply the same way to Genie and to any
external MCP client.

**A model must never produce approval.** Approval is a property of the user's own words at a specific state
(PREVIEWED / AWAITING_RECONFIRM). It is classified by a deterministic parser, and anything containing a change
counts as a modification. The server then checks a single-use confirmation bound to a snapshot hash. A model, or an
injected description, that "decides" to order has no path to `place_order`.

**Catalogue text is untrusted data.** The dataset README warns that some descriptions contain injections; the
audit flags 8 of them. Raw descriptions are stored but never returned to clients or sent to the model. A safe
description generated from cuisine and city replaces them.

**Final-answer accuracy is not enough; judge the trajectory and the end state (ACEBench, TRAJECT-Bench).**
ACEBench scores tool use without an LLM judge and has a category for ambiguous or incomplete instructions, where the
right move is to ask rather than act. TRAJECT-Bench reports that final-answer metrics miss wrong tool choice,
parameters and ordering, and adds trajectory metrics. The eval runner records every tool call per turn and fails an
intent if `place_order` comes before an approval or if an order differs from the preview the user approved.
Clarification expectations require that no mutating tool was called. The oracle judges the persisted orders, not the
agent's text.

**Multi-turn state drifts unless it is versioned.** Genie sessions carry a version and a short lease. The cart has
its own version, and a confirmation binds cart, profile, catalogue and alias-dictionary versions plus a snapshot
hash. A change anywhere makes the old confirmation stale, so it can never authorise a different order.

**Concurrency: never hold a transaction across slow I/O (PostgreSQL locking).** Row locks are held until the
transaction ends. The previous Genie design kept a `FOR UPDATE` session lock and a pooled connection open through
LLM and MCP calls. The MCP tools then needed more connections from the same pool, so starvation was possible. The
lease replaces that lock with two short transactions, and `tests/agent/test_lease_pool.py` shows it holds up at 4×
the pool size. Order placement keeps short row locks in a fixed order (catalogue → cart → profile → confirmation). A
unique constraint on `orders.confirmation_hash` makes duplicate orders impossible even under races.

**An empty allergen list does not prove absence.** The dataset records 7 allergen tags. 875 dishes have an empty
list, which means only that no allergens are listed. Previews say so and never claim freedom from cross-contact.
Tags outside the known set make a dish UNVERIFIED (blocked). User allergies the catalogue cannot represent (sesame,
fish, mustard, ...) block ordering instead of passing silently. Mapping lactose to the dairy tag is documented as a
conservative blocking policy, not as a medical equivalence.

**Protocol revision.** The installed SDK (`mcp` 2.4.1, `LATEST_PROTOCOL_VERSION` 2026-07-28) negotiates the
protocol version with each client. It serves 2026-07-28 clients and older clients that use the initialize handshake.
The protocol tests run the official client in both legacy and auto modes. We use its Streamable HTTP transport in
stateless JSON mode at exactly `/mcp`. A present, disallowed `Origin` is rejected with 403 and an unknown `Host` is
rejected, as the 2025-11-25 text requires. We add no transport code of our own. In stateless mode the server holds no
protocol session, so it depends on none of the session features that changed between the two revisions.
