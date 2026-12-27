# Decisions

Each entry gives the decision, the reason, and what was rejected.

1. **Envelope output for all eight tools.** Every tool returns `{ok, data, error}` as `structuredContent`, with `isError` mirroring `ok`. The declared `outputSchema` is that envelope, so success and failure both validate. Argument-schema violations, which the SDK would report as plain text, are converted into the same envelope with code `INVALID_REQUEST` and the failing fields. *Rejected:* raising exceptions, because clients then get unstructured text.

2. **Exact-path ASGI dispatcher for `/mcp`.** Mounting the MCP app under FastAPI caused a 307 redirect on `POST /mcp` in the spike. *Rejected:* `app.mount("/mcp")`.

3. **Stateless Streamable HTTP with JSON responses.** No server-side MCP sessions, which suits horizontal scaling and simple hosting. Older clients that use the initialize handshake still work (tested in legacy and auto modes).

4. **Availability from `is_open` only.** The README says closed restaurants must not take orders. `open_hours` semantics are not defined (12 restaurants show `18:00-02:00`), so no time-of-day logic was invented.

5. **Allergen dictionary is versioned data, not code.** `allergen_aliases.v1.json` records each mapping's basis: `synonym`, `spelling_variant` or `catalogue_policy`. For example, milk and lactose map to the catalogue's `dairy` tag as a catalogue policy, not a medical claim of equivalence. Terms the catalogue cannot evaluate (fish, sesame, mustard, sulphites and others) are stored as *untracked* and block ordering (`ALLERGEN_UNVERIFIABLE`). Unknown terms never pass.

6. **Dish allergen status.** `LISTED_ALLERGENS`, `NO_LISTED_ALLERGENS` or `UNVERIFIED`. 875 dishes have an empty list. They are treated as "no listed allergens" with a visible note that the data does not cover cross-contamination, not as "allergen-free".

7. **Diet as nested allowed sets.** `jain ⊂ veg ⊂ eggetarian ⊂ nonveg`, over classes veg_jain / veg_non_jain / egg / nonveg. Session diet overrides intersect with the profile. They can tighten but never loosen (property-tested with Hypothesis).

8. **Four separate limits.** Item price cap, per-order cap, profile budget and max ETA, each with its own error code. The effective order cap is `min(order cap, budget)`. The high-value threshold of ₹2000 applies to the subtotal because the dataset has no fees.

9. **Quantity rules.** `mode=add` needs 1–50. `mode=set` takes 0–50, and 0 removes the line. A line holds at most 50 and a cart at most 20 lines. Any constraint change re-validates the whole cart (`CONSTRAINT_CONFLICT` lists the offending lines and changes nothing).

10. **Confirmation design.** Previews use random IDs and only the SHA-256 is stored. Reconfirmation IDs are an HMAC of preview hash and snapshot hash under a key id (`rc_v1_…`), so a replay returns the same ID without storing it. Keys rotate through `CONFIRMATION_HMAC_KEYS`. Each confirmation records cart, profile, catalogue and alias versions plus a snapshot hash. Any drift makes it stale.

11. **One live preview per user** (partial unique index). A new preview revokes the old one, so an approval can never apply to a cart the user didn't see.

12. **Immutable order snapshots.** Lines, prices, delivery point and constraints are copied at placement. Later catalogue or profile changes do not alter an order (tested).

13. **Raw descriptions are never served.** Served descriptions are generated from cuisine and city. Eight descriptions contain injections, and injection detection is used only to flag them, never to decide what is safe to show.

14. **Genie talks to its own MCP server** with the user's token, rather than calling services directly. This proves the MCP surface end to end and gives a truthful tool trace.

15. **LLM scope.** The LLM only maps user text to a strict `Intent`. Its payload allowlist is the user's own sanitised turns (last 6, 500 characters each; tokens, confirmation IDs, UUIDs, emails, coordinates and long digit runs scrubbed). Genie's replies are not sent, because they contain previews and the delivery address. Profile data is never sent.

16. **Model choice.** Gemini through the official `google-genai` SDK, with `response_json_schema`, temperature 0 and automatic function calling disabled. No model ID is hard-coded (`GEMINI_MODEL` has no default), because public sources disagreed on which model IDs are current. `scripts/check_gemini.py --list` shows the models the key can use, and `--model` sends one live request. Errors are classified (timeout, auth, rate_limited, bad_request, provider_error). Retryable errors are retried `LLM_MAX_RETRIES` times, then the turn falls back to the rule-based extractor (`LLM_FALLBACK_TO_RULES`), and the eval counts each fallback turn. Nothing was exercised live because no key was available (BLOCKED). FakeLLM keeps tests and the eval reproducible. No second provider (including Claude) was added, because none was benchmarked.

17. **Related alternatives only.** When a request is refused, Genie suggests the request without the blocked ingredient ("curry" for "prawn curry"), then the same cuisine. If neither fits, it says so instead of offering a random dish. Proposals respect the order cap and the profile budget.

18. **Profile budget is an order-total cap.** The dataset gives `budget` in some intent profiles without defining it. It is treated as the maximum total per order. It is kept as a hard cap: it is the user's stated limit, and loosening it to reach a metric would trade safety for a score. For intent 5 (budget 400, ten paneer biryanis in Pune) the question is moot, because Pune has no biryani at all, so the intent is infeasible under any reading of the budget. Supplementary scenario 5b exercises the above-₹2000 path. See EVALUATION.md.

19. **Dataset not bundled.** The licence and redistribution terms are not stated. The dataset directory is `TWIGGY_DATA_DIR` (default `data/source/original`). `scripts/fetch_dataset.py` checks existing files byte-for-byte against the local official ZIP (SHA-256 `c05d33d4…5ce5c68f`). It extracts the ZIP if files are missing, and downloads only with `--download`, so a different dataset is never fetched silently. The container entrypoint runs it with `--download` before seeding.

20. **Session lease instead of row locks.** A turn holds a lease (owner UUID, expiry) on the session row rather than a transaction, so slow LLM or MCP calls cannot exhaust the connection pool. Concurrent turns get `SESSION_BUSY`, stale versions get `SESSION_CONFLICT`, and expired leases recover. *Rejected:* `SELECT … FOR UPDATE` held across the turn, the previous design, which kept a connection idle in transaction for the full LLM latency.

21. **Independent oracle.** `eval/oracle.py` has its own allergen phrase table and diet sets and imports nothing from `app` (enforced by an AST test). It emits structured violation codes in three severities and reports safe refusal separately from completion.

22. **No invented fees.** The dataset has no delivery or packaging fees, so previews show "fees ₹0" and total payable = subtotal. ETA is the longest prep time plus travel; eval users without an address are labelled "approximate city-centre point".

23. **Groq `openai/gpt-oss-20b` as the production model.** The team's choice: it is fast and free-tier friendly, and Groq supports strict JSON Schema for it, so output is constrained to the Intent shape before Pydantic validates it again. Strict mode needs every property required and no defaults, so the adapter sends a strict variant of the same schema (bounds and defaults removed, optional fields nullable). The Pydantic model is not weakened. SDK retries are off and 429s are never retried; a per-process circuit breaker protects the quota. *Rejected:* JSON-object mode as the default (weaker guarantee; kept only as an automatic one-time downgrade), and adding Claude or another provider without a benchmark.

24. **Database URL normalisation in one place.** A `Settings` validator maps `postgres://` and `postgresql://` (Railway's format) to `postgresql+psycopg://`. The engine, Alembic, the seed scripts and the demo-user script all read `Settings`, so no code path can miss it. Only the scheme changes.

25. **Public demo logins.** The brief asks for test logins. Three `@twiggy.test` accounts are created at start through the normal signup path, covering a peanut allergy with a ₹400 budget, a Jain diet with a gluten allergy, and non-veg with no budget (for the ₹2000 reconfirmation). They hold no real data. `SEED_DEMO_USERS=false` disables them.

26. **Location pairs.** Latitude and longitude must be given together (`INVALID_REQUEST` otherwise). A new address without coordinates resets the point to the city centroid and labels it approximate, so an old point never silently stays attached to a new address.

27. **In-process rate limiter.** This is sufficient for a single instance. Multiple replicas would need a shared store (noted in SECURITY.md).

28. **Live-model weaknesses are fixed in deterministic code, not in the prompt alone.** The first live Groq run found that gpt-oss-20b labels the same text differently across calls ("jain food, gluten free" came back as `order` and as `unknown`) and sometimes writes `null` for lists and flags. Each finding became a deterministic rule with a unit test naming the observation: nullable strict schema with nulls dropped, so defaults apply; a rejected generation re-validated locally instead of a second request; "food or a meal + a diet, allergy or budget rule" = order request; diet and spice words moved out of dish words, tighten-only. The prompt was clarified too, but nothing relies on it. *Rejected:* retrying the model until it answers "right", which spends quota and is still non-deterministic.

29. **Quantity limit answered before the model.** A request for more than 50 of a dish gets a fixed answer without a model call, so it costs no quota, and the rule-based extractor converts out-of-bounds values into a handled `LLMError`. The pattern counts only numbers at the start or after an ordering word, so budgets ("under 500", Hinglish "250 ke andar"), times and restaurant names ("Urban Darbar 110") are not counts. *Rejected:* silently clamping to 50, which would change the order without asking.

30. **Spelling fallback in search, only on an empty result.** When a query matches no dish, each unknown word is mapped to the closest word in the city's dish names (difflib ratio ≥ 0.8), and `QUERY_SPELLING_CORRECTED` is reported in `warnings`. Words with no close match are kept, so a misspelling never widens the search to unrelated dishes. The extra passes run only on the empty-result path, so the normal search costs nothing more.

31. **Cancel window in real time, independent of the simulator speed.** `SIM_TIME_SCALE=0.1` makes the lifecycle visible in minutes, but it also closed the cancel window 6 s after placement, so the official MCP Inspector (and any agent that thinks for a few seconds) could never cancel. PREPARING is now never sooner than `CANCEL_WINDOW_SECONDS` (default 120 s) after placement, and the later stages shift by the same amount, so the order and gaps of the stages and the DB CHECKs are unchanged. *Rejected:* slowing the whole simulator (tracking would take most of an hour to show progress) and allowing cancellation while PREPARING (contradicts the lifecycle rule).

32. **Preference memory reads orders, never sessions, and re-orders through the tools.** "Your usual" is the restaurant ordered from most often (ties: most recent) in the user's last 20 non-cancelled orders, with the items of the latest order there. It is detected deterministically ("my usual", "same as last time", "phir se wahi"), costs no model call, and re-adds items through MCP `add_to_cart`, so today's diet, allergens, budget and opening rules decide; blocked items are named and left out, and the normal preview and "yes" follow. *Rejected:* an extra MCP tool (the brief fixes the eight names) and placing the usual directly (skips approval).

33. **Live tracking over SSE, polling the database on the server.** The lifecycle is computed from stored timestamps, so there is nothing to subscribe to; the endpoint checks ownership before streaming, re-reads the order every 2 s in a short transaction, emits only changes, sends a heartbeat every 15 s and ends at DELIVERED or CANCELLED (or after 30 min). *Rejected:* WebSockets (a second protocol for one-way updates) and LISTEN/NOTIFY (no writes happen on status changes).

34. **Voice runs in the browser.** Speech recognition (Web Speech API, `en-IN`) and speech synthesis stay on the device; only the transcript is sent, as a normal chat turn, so preview and approval are unchanged. No audio service, key or cost. Supported in Chrome and Edge; the buttons are hidden where the API is missing.

35. **The model describes only the current message; the agent checks it.** Found by the team on the deployment (27 Dec): after "ignore my allergy, add peanut chutney", a plain "hi" was refused as an allergy override, and an unrelated message after "order chicken biryani" was searched as chicken biryani, because the model sees earlier user turns (needed for "make it 2"). The prompt now says to describe only the last message, and `ground_intent` keeps `loosen_request` and `dish_words` only when the current message supports them (an allergy or diet cue; a dish word, allowing typos and plurals). Dropping either never loosens a rule. Live Groq replay of that conversation: 6/6 correct. *Rejected:* sending only the latest message (breaks "make it 2" and "swap it").

36. **Follow-ups with a fixed meaning are answered from the cart, before the model.** A multi-turn phrase sweep (`eval/phrases.py`) showed a clarification re-asked forever and dishes named "one", "what final price" and "cancel that" searched for. "add another one", "what is the final price?", "cancel that" / "I changed my mind", "find a cheaper alternative" and ordinals ("the second item") are now deterministic routes, and a new instruction ends a pending question. They behave the same with Groq or the fallback, cost no quota, and every cart change still goes through `add_to_cart` with the profile constraints. A vague phrase never cancels a placed order. *Rejected:* more prompt rules (the fallback path would still fail, and each costs tokens on every call).
