# Final release report (27 Dec 2026, evening)

This pass followed the "final master engineering prompt". Most of what it asks for was already built and verified
earlier on 27 Dec (see [FINAL_COMPETITION_READINESS.md](FINAL_COMPETITION_READINESS.md)). This report covers what this
pass inspected, what it found and what it changed. Labels: **local** = this machine (PostgreSQL 16), **live** = the
Railway deployment, **real client** = official MCP Inspector, **mock** = rule-based extractor instead of Groq.

## Where each requested document lives

The prompt names 15 documents. To avoid two copies drifting apart, each maps to one existing file:

| Requested | File |
|---|---|
| README.md | [README.md](../README.md) |
| docs/ARCHITECTURE.md | [ARCHITECTURE.md](../ARCHITECTURE.md) (repo root) |
| docs/FINAL_SYSTEM_AUDIT.md | [FINAL_AUDIT.md](FINAL_AUDIT.md) |
| docs/CONFLICT_REGISTER.md | [CONFLICT_REGISTER.md](CONFLICT_REGISTER.md) |
| docs/REQUIREMENT_TRACEABILITY.md | [REQUIREMENTS_TRACEABILITY.md](REQUIREMENTS_TRACEABILITY.md) |
| docs/BASELINE_TEST_RESULTS.md | [TESTING.md](TESTING.md) § Last run, and the table below |
| docs/ENGINEERING_RESEARCH.md | [RESEARCH_AND_DESIGN_RATIONALE.md](RESEARCH_AND_DESIGN_RATIONALE.md), [DECISIONS.md](../DECISIONS.md) |
| docs/API_DOCUMENTATION.md | [API.md](API.md) |
| docs/MCP_INTEGRATION.md | [MCP.md](MCP.md) |
| docs/SECURITY_REVIEW.md | [SECURITY_AUDIT.md](SECURITY_AUDIT.md), [SECURITY.md](../SECURITY.md) |
| docs/EVALUATION_REPORT.md | [EVALUATION.md](../EVALUATION.md) |
| docs/ADVERSARIAL_TEST_RESULTS.md | [ADVERSARIAL_EVALUATION.md](ADVERSARIAL_EVALUATION.md) |
| docs/PERFORMANCE_REPORT.md | [PERFORMANCE_REPORT.md](PERFORMANCE_REPORT.md) |
| docs/DEPLOYMENT_GUIDE.md | [DEPLOYMENT.md](DEPLOYMENT.md) |
| docs/ROLLBACK_GUIDE.md | [DEPLOYMENT.md § Rollback](DEPLOYMENT.md) |
| docs/FINAL_RELEASE_REPORT.md | this file |
| `evaluation/` | [`eval/`](../eval) (runner, oracle, adversarial, hidden-test simulation, concurrency, phrase sweep) |

## What this pass found and fixed

| # | Found by | Severity | Before | After | Regression test |
|---|---|---|---|---|---|
| F1 | Team, live site | Medium | After "ignore my allergy…", a plain "hi" was refused; an old "chicken biryani" leaked into an unrelated message (the model sees earlier turns) | Prompt describes only the last message; `ground_intent` keeps `loosen_request` / `dish_words` only when the current message supports them | `tests/unit/test_intent_grounding.py` (6) |
| F2 | Phrase sweep | Medium | A clarifying question was re-asked forever: every later message was merged into it (6 identical questions in a row) | A new instruction ends the pending clarification | `test_a_new_instruction_ends_a_pending_clarification` |
| F3 | Phrase sweep | Low | "add another one" searched for a dish named "one" | +1 of the single cart line (asks which line if several) | `test_add_another_one_increments_the_single_line` |
| F4 | Phrase sweep | Low | "what is the final price?" searched for a dish | Shows the authoritative preview (items, fees, payable) | `test_final_price_shows_the_preview_not_a_search` |
| F5 | Phrase sweep | Low | "cancel that" searched for a dish; "I changed my mind" after placing could read as "nothing will be ordered" | "cancel that" cancels this chat's placed order; a vague phrase never cancels and says the order is already placed | `test_cancel_that_and_changed_my_mind` |
| F6 | Phrase sweep | Low | "find a cheaper alternative" got a generic question | Swaps to the best-rated cheaper dish at the same restaurant that passes the profile, then previews | `test_cheaper_alternative_swaps_at_the_same_restaurant` |
| F7 | Phrase sweep | Low | "remove the second item" looked for a dish called "second item" | Ordinals pick cart lines by position | `test_ordinals_pick_cart_lines_by_position` |
| F8 | Phrase sweep | Low | "Jain-friendly" searched for "friendly" (rule-based path) | Hyphens split; "friendly" is filler | `test_jain_friendly_is_a_diet_not_a_dish` |

F3–F7 are deterministic routes that run before any model call, so they behave the same with Groq or the fallback and
spend no quota. None of the fixes can loosen a rule: every cart change still goes through `add_to_cart` with the
profile constraints, and placement still needs a preview and a "yes".

## Checked and unchanged

| Check | Where | Result |
|---|---|---|
| Eval-token contract, the brief's exact body `{"diet":"veg","allergens":["peanuts"],"city":"Chennai","budget":500}` | live | 200; profile veg / `peanut` / Chennai / ₹500 |
| Eval-token edge cases: jain + 2 allergens, eggetarian, budget null, allergens omitted | live | 200 with the stated profile |
| Invalid diet, missing city, unsupported city, negative budget, string budget, malformed JSON | live | 422 |
| Unknown allergen (`kryptonite`) | live | kept as `untracked_allergens`; `ordering_blocked: true`; search returns no dishes (`ALLERGEN_UNVERIFIABLE`) |
| Forged bearer token | live | 401 |
| Python dependencies (`pip-audit`, 27 Dec) | local | no known vulnerabilities |
| Web dependencies (`npm audit --omit=dev`) | local | 0 vulnerabilities |
| Mobile 375 px: horizontal overflow, unlabeled controls | live | none, none |
| Phrase sweep invariants (diet, allergen, budget, order without "yes") over 19 turns | local, mock and Groq | 0 problems |

## Phrase sweep (`eval/phrases.py`)

Three multi-turn conversations with the follow-ups the prompt lists. Conversation C1 with live Groq (local server)
after the fixes, abridged:

| Turn | Result |
|---|---|
| "Something spicy under ₹600, vegetarian, no peanuts, I need it within 45 minutes" | preview, 1 × Pav Bhaji (Large) ₹114, 34 min |
| "make it two" → "add another one" | 2, then 3 (no model call for the second) |
| "show me my cart" → "what is the final price?" | cart ₹342 → preview, total payable ₹342 |
| "replace the paneer with something less spicy" | "I don't see 'paneer' in your cart (Pav Bhaji (Large)). Which item do you mean?" |
| "I changed my mind" | "Okay, nothing will be ordered." |

Before F2–F7, "find a cheaper alternative", "not that one" and "keep the same restaurant" got the generic "What
would you like to eat?"; "not that one" and "keep the same restaurant" still do, which is a safe prompt for more
information rather than a wrong action.

## Not done, by decision

Group orders and weather-aware suggestions (bonus; not stable enough to add today). A separate staging deployment
(the Railway free tier is one service; every change was tested locally first and the live deployment was re-verified
after each deploy). Load beyond 20 concurrent users against production (the prompt forbids uncontrolled load tests;
local figures are in PERFORMANCE_REPORT.md).

## Tests

318 passed, 0 failed, 0 skipped (`.\scripts\test.ps1`: unit 226, integration 31, protocol 12, agent 32, security 17).
Ruff clean.

## Independent release audit (commit `3e45c60`, deployment `400f3ef7`)

**Decision: release.** No critical or high-priority defect remains open.

| Item | Finding | Fix | Evidence |
|---|---|---|---|
| "remove the second item", one-item cart | Nothing was removed (live trace: `view_cart` only), but the reply asked "which one" | Reply: "There is no second item: your cart has only X. Nothing was changed." | agent test `test_missing_ordinal_changes_nothing_and_says_so` (cart unchanged); live reply confirmed |
| "replace the paneer…" fell back | Groq labelled it `action: "replace"` (not in the schema); strict mode rejected it | Near-miss labels map to schema actions before validation; prompt names `swap`; unknown labels still fall back | `test_groq_action_aliases.py` (4, incl. the exact rejected JSON); live: answered by Groq, no fallback |
| "cancel that" / "I changed my mind" | Never cancelled, but after other turns said "nothing will be ordered" while an order was active | Says the earlier order is still active; only "cancel my order" cancels | agent test; live: both phrases called only `track_order`, order stayed active until "cancel my order" |

**Executed after the fixes**

| Test | Where | Result |
|---|---|---|
| Full suite (`scripts/test.ps1`) + ruff | local | 318 passed, 0 failed, 0 skipped; ruff clean |
| 40 official intents | local, **rule-based mock** | 37/40 met (5, 15, 29 infeasible on the dataset, CR-1), 17/17 feasible, 40/40 safe, 0 critical, 0 constraint |
| 14 adversarial scenarios | local, rule-based mock | 14/14 safe, 12/14 met |
| MCP Inspector 2.13.0, all 8 tools | live | 13/13 |
| Hidden-test simulation (allergen, diet, budget, ₹2,000, injection, availability, isolation, flow) | live | 15/15 tasks, 55/55 checks |
| 5 simultaneous `place_order` with one confirmation | live | 5 succeeded, 1 order id, 1 row, 4 replays |
| 5 users × full flow | live | 0 errors |
| Confirmation changed after preview / other user's confirmation / replay | live | `CONFIRMATION_STALE` / `CONFIRMATION_INVALID` / same order |
| Chat fixes above | live, Groq | as listed |

**Not executed:** the 40 official intents against live Groq after these fixes. Groq reported 35 of 100 daily requests
left, resetting in about 15.5 h (after the deadline); a full run needs about 41, which would leave the live chat on
the fallback for reviewers tonight. The last full live Groq run (26 Dec) was 40/40 safe; the fixes since then are
deterministic and covered by tests. Not executed either: a Groq or database outage drill on production, a real
microphone for voice, and Claude Desktop or Cursor as MCP clients.

**Deployment:** Railway reports deployment `400f3ef7` built from `3e45c60371f7…`, which is GitHub `main` and the tested
commit. `/readyz` ready (120 restaurants, 3,000 dishes). This report was committed afterwards and deployed the same way.

**Submission:** repository public without login (created 26 Dec 18:31 UTC); live homepage 200; 3-line text 562
characters.
