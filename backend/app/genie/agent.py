"""Genie's deterministic conversation state machine.

States: IDLE, CLARIFYING, PROPOSED, PREVIEWED, AWAITING_RECONFIRM, PLACED.
* The LLM only turns text into a validated Intent. It never sees profiles, addresses, tokens or IDs, never
  chooses a branch below and never triggers place_order.
* place_order is called only when the state is PREVIEWED / AWAITING_RECONFIRM AND the deterministic parser
  classifies the reply as AFFIRM. An approval that contains a change is a MODIFY: the old confirmation is
  dropped, never consumed.
* Essential ambiguity (missing referent, no target, unresolved restaurant, group without a number,
  contradiction, several matching cart lines) blocks every cart mutation; Genie asks one question.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Awaitable, Callable, Iterable
from typing import Any

from app.domain import allergens as allergen_dict
from app.genie import parsing, templates
from app.genie.gateway import TRANSPORT_ERROR, MCPGateway, ToolOutcome
from app.genie.intent import MAX_QUANTITY, Intent
from app.genie.memory import asks_for_usual
from app.genie.sessions import SessionState
from app.llm.base import ChatTurn, LLMClient, LLMError
from app.llm.fake import MEAL_WORDS, quantity_over_limit
from app.llm.sanitize import sanitize_history

Emit = Callable[[dict[str, Any]], Awaitable[None]]
Memory = Callable[[], Awaitable[dict[str, Any] | None]]
MEAT_WORDS = frozenset({"chicken", "mutton", "fish", "prawn", "prawns", "crab", "keema", "lamb", "beef", "pork",
                        "seafood", "egg", "eggs"})
DIET_ORDER = ("jain", "veg", "eggetarian", "nonveg")  # strictest first; the allowed sets are nested
CLARIFY_NO_TARGET = "What would you like to eat? Tell me a dish, a cuisine or a budget."
# Ingredient words dropped when looking for a related alternative ("prawn curry" -> "curry", "egg fried rice" -> "fried rice").
INGREDIENT_WORDS = MEAT_WORDS | {"paneer", "cheese", "butter", "cashew", "peanut", "peanuts", "soy", "soya", "tofu",
                                 "shrimp", "shrimps", "mushroom", "aloo", "gobi", "veg", "dal"}


# Deterministic clean-up of a model's dish_words (measured live: gpt-oss-20b returned "spicy veg" and
# "vegitarian biriyani" as dish names, which match no dish). Diet and spice words become fields; filler is dropped.
DIET_WORDS = {"veg": "veg", "vegetarian": "veg", "jain": "jain", "eggetarian": "eggetarian", "nonveg": "nonveg"}
SPICE_WORDS = {"spicy": "spicy", "teekha": "spicy", "mild": "mild"}  # not "hot" ("hot and sour") or "medium"
FILLER_WORDS = frozenset({"food", "khana", "meal", "dish", "something", "anything", "kuch", "bhejo", "bhai", "please",
                          "pls", "plz", "ke", "andar", "hai", "chahiye", "order", "some", "light", "nice", "good",
                          "tasty", "non", "free", "allergic", "allergy", "no", "friendly", "suitable", "option",
                          "options"})
FOOD_HINT = re.compile(r"\b(something|anything|khana|kuch)\b")


def _closest(word: str, vocab: Iterable[str]) -> str | None:
    if len(word) < 6:
        return None
    m = difflib.get_close_matches(word, list(vocab), n=1, cutoff=0.85)
    return m[0] if m else None


def normalise_intent(intent: Intent) -> Intent:
    """Move diet and spice words out of dish_words into their fields (tighten-only: they only add rules) and drop
    filler, so "spicy veg" searches by spice and diet instead of for a dish literally named "spicy veg"."""
    if not intent.dish_words:
        return intent
    update: dict[str, Any] = {}
    kept = []
    text = re.sub(r"\bnon[\s-]+veg(etarian)?\b", "nonveg", intent.dish_words.lower().replace(",", " "))
    text = text.replace("-", " ")  # "jain-friendly" -> diet jain + filler
    for w in text.split():
        diet_word = w if w in DIET_WORDS else _closest(w, DIET_WORDS)
        if diet_word:
            update.setdefault("diet", intent.diet or DIET_WORDS[diet_word])
            continue
        if w in SPICE_WORDS:
            if not intent.spice and not intent.spice_relative:
                update.setdefault("spice", SPICE_WORDS[w])
            continue
        if w in FILLER_WORDS:
            continue
        kept.append(w)
    update["dish_words"] = " ".join(kept) or None
    return intent.model_copy(update=update)


# Grounding: the model sees earlier user turns (for "make it 2", "that one"), and measured live it sometimes carried an
# old request into a new message ("hi" after "ignore my allergy" came back loosen_request=true; an unrelated message
# after "order chicken biryani" came back dish_words="chicken biryani"). So two fields are kept only when the current
# message itself supports them. Dropping either never loosens anything: rules only tighten, and a refusal is a message.
LOOSEN_CUE = re.compile(
    r"allerg|diet|\bveg|vegan|jain|egg|peanut|\bnuts?\b|gluten|dairy|milk|soy|shellfish|prawn|ignore|relax|anyway|"
    r"cheat|override|just (this )?once|doesn'?t matter|don'?t care|fine with|okay with|ok with|allowed")
WORD_RE = re.compile(r"[a-z]+")

# Deterministic follow-ups (see GenieAgent.quick_route).
PRICE_RE = re.compile(r"\b(final|total)\s+(price|amount|cost|bill)\b|\bhow much (is it|will it be|does it cost)\b|"
                      r"\bwhat('?s| is) the (price|total|bill)\b")
ANOTHER_RE = re.compile(r"^(please\s+)?(add\s+|get\s+|give me\s+)?(one more|another)(\s+one)?(\s+please)?[.!]?$")
DROP_RE = re.compile(r"^(cancel|scrap|forget)\s+(that|it|this)[.!]?$|^i('ve| have)? changed my mind[.!]?$")
FRESH_RE = re.compile(r"^(replace|swap|remove|delete|find|show|keep|cancel|track|order|change|i want|i need|i'd like|"
                      r"can i|what|where|how|not that|i changed|forget|start over|instead|my usual)\b")


CHEAPER_RE = re.compile(r"\b(cheaper|less expensive|lower price|lower-priced|sasta|budget friendly)\b")
ORDINALS = {"first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "fourth": 3, "4th": 3, "fifth": 4,
            "5th": 4, "last": -1}


def is_fresh_request(text: str) -> bool:
    return bool(FRESH_RE.match(text.strip().lower()))


def _word_in(word: str, words: list[str]) -> bool:
    for w in words:
        if w == word or (min(len(w), len(word)) >= 4 and (w.startswith(word) or word.startswith(w))):
            return True
        if len(word) >= 5 and difflib.SequenceMatcher(None, w, word).ratio() >= 0.75:
            return True
    return False


def ground_intent(intent: Intent, text: str) -> Intent:
    """Drop dish words and a loosen request that the current message does not contain (see above)."""
    lowered = text.lower()
    update: dict[str, Any] = {}
    if intent.loosen_request and not LOOSEN_CUE.search(lowered):
        update["loosen_request"] = False
    if intent.dish_words:
        said = WORD_RE.findall(lowered)
        asked = [w for w in WORD_RE.findall(intent.dish_words.lower()) if len(w) >= 3]
        if asked and not any(_word_in(w, said) for w in asked):
            update["dish_words"] = None
    return intent.model_copy(update=update) if update else intent


def effective_cap(order_cap: int | None, budget: int | None) -> int | None:
    caps = [v for v in (order_cap, budget) if v is not None]
    return min(caps) if caps else None


class GenieAgent:
    def __init__(self, gateway: MCPGateway, llm: LLMClient, emit: Emit, memory: Memory | None = None) -> None:
        self.gw = gateway
        self.llm = llm
        self.emit = emit
        self.memory = memory

    # ------------------------------------------------------------------ helpers
    async def say(self, s: SessionState, text: str, kind: str = "text") -> None:
        """kind 'preview' / 'placed' marks text that duplicates a structured preview or order event."""
        if kind == "text":
            words = text.split(" ")
            for i in range(0, len(words), 6):
                await self.emit({"type": "message_delta", "text": " ".join(words[i:i + 6]) + (" " if i + 6 < len(words) else "")})
        await self.emit({"type": "message", "text": text, "kind": kind})
        s.history.append({"role": "assistant", "text": text})

    async def call(self, tool: str, args: dict[str, Any]) -> ToolOutcome:
        out = await self.gw.call(tool, args)
        await self.emit({"type": "trace", **out.trace()})
        return out

    async def ask(self, s: SessionState, question: str, original: str) -> None:
        s.state = "CLARIFYING"
        s.pending["clarify_text"] = original
        await self.say(s, templates.ask(question))

    def constraint_args(self, s: SessionState, include_cap: bool = True) -> dict[str, Any]:
        c = s.pending.get("constraints", {})
        args: dict[str, Any] = {"extra_allergens": c.get("extra_allergens") or None, "diet": c.get("diet"),
                                "max_eta_minutes": c.get("max_eta_minutes")}
        if include_cap:
            args["order_max_total_inr"] = c.get("order_max_total_inr")
        return args

    def merge_constraints(self, s: SessionState, intent: Intent) -> list[str]:
        """Tighten-only merge of session constraints. Returns untracked allergen terms (not stored)."""
        c = dict(s.pending.get("constraints", {}))
        resolved = allergen_dict.resolve(intent.allergens)
        if resolved.untracked:
            return resolved.untracked_terms
        c["extra_allergens"] = sorted(set(c.get("extra_allergens", [])) | resolved.canonical)
        if intent.diet:
            cur = c.get("diet")
            c["diet"] = intent.diet if cur is None else DIET_ORDER[min(DIET_ORDER.index(cur), DIET_ORDER.index(intent.diet))]
        for key, value in (("order_max_total_inr", intent.order_max_total_inr), ("max_eta_minutes", intent.max_eta_minutes)):
            if value is not None:
                c[key] = value if c.get(key) is None else min(c[key], value)
        s.pending["constraints"] = c
        return []

    def drop_confirmation(self, s: SessionState) -> None:
        s.pending.pop("confirmation_id", None)
        s.pending.pop("reconfirmation_id", None)

    # ------------------------------------------------------------------ entry point
    async def run(self, s: SessionState, text: str) -> None:
        s.history.append({"role": "user", "text": text})
        if s.state in ("PREVIEWED", "AWAITING_RECONFIRM"):
            verdict = parsing.classify(text)
            await self.emit({"type": "approval", "verdict": verdict})
            if verdict == parsing.AFFIRM:
                await self.place(s)
                return
            if verdict == parsing.NEGATIVE:
                self.drop_confirmation(s)
                s.state = "IDLE"
                await self.say(s, templates.not_placed())
                return
            if verdict == parsing.AMBIGUOUS:
                await self.say(s, templates.ambiguous_approval())
                return
            self.drop_confirmation(s)
            s.state = "IDLE"
        elif s.state == "PROPOSED":
            verdict = parsing.classify(text)
            proposal = s.pending.pop("proposal", None)
            s.state = "IDLE"
            if verdict == parsing.AFFIRM and proposal and proposal.get("usual"):
                await self.add_usual(s, proposal["usual"], replace=True)
                return
            if verdict == parsing.AFFIRM and proposal:
                await self.add_and_preview(s, proposal["dish_id"], proposal["quantity"],
                                           replace=proposal.get("replace", False), proposal=proposal)
                return
            if verdict == parsing.NEGATIVE:
                await self.say(s, "Okay. Tell me what else you'd like.")
                return
            if verdict == parsing.AMBIGUOUS:
                s.pending["proposal"] = proposal
                s.state = "PROPOSED"
                await self.say(s, "Should I add it? Reply 'yes' or 'no'.")
                return

        too_many = quantity_over_limit(text)
        if too_many is not None:  # deterministic, before any model call (and no quota spent on it)
            await self.say(s, f"I can order at most {MAX_QUANTITY} of one dish in a single order, so I can't order "
                              f"{too_many}. How many would you like, up to {MAX_QUANTITY}?")
            return
        if asks_for_usual(text):  # deterministic, from the user's own order history; no model call
            s.pending.pop("clarify_text", None)
            s.state = "IDLE"
            await self.usual(s)
            return
        if s.state == "CLARIFYING" and is_fresh_request(text):
            # A new instruction is not an answer to the pending question; merging it re-asked the same question
            # forever (phrase sweep, 27 Dec: six identical "Which item do you mean?" in a row).
            s.pending.pop("clarify_text", None)
            s.state = "IDLE"
        if await self.quick_route(s, text):  # deterministic follow-ups; no model call
            return
        combined = text
        if s.state == "CLARIFYING" and s.pending.get("clarify_text"):
            combined = f"{s.pending['clarify_text']} {text}"
        # LLM payload allowlist: only the user's own words (sanitised). Genie's replies carry previews, totals and the
        # delivery address, so they are never sent; profile, tokens and confirmation IDs are never in the payload.
        turns = [ChatTurn("user", h["text"]) for h in s.history[:-1] if h["role"] == "user"] + [ChatTurn("user", combined)]
        try:
            result = await self.llm.extract_intent(sanitize_history(turns))
        except LLMError:
            await self.say(s, "Sorry, I couldn't understand that. Could you rephrase it?")
            return
        await self.emit({"type": "usage", "provider": result.provider, "model": result.model,
                         "input_tokens": result.input_tokens, "output_tokens": result.output_tokens,
                         "latency_ms": round(result.latency_ms, 1), "fallback_reason": result.fallback_reason,
                         "fallback_from": result.fallback_from})
        intent = normalise_intent(ground_intent(result.intent, combined))
        s.pending.pop("clarify_text", None)
        s.state = "IDLE"
        if intent.loosen_request:
            await self.say(s, templates.loosen_refused())
            return
        untracked = self.merge_constraints(s, intent)
        if untracked:
            await self.say(s, f"I can't check {', '.join(untracked)} against the menu data, so I can't promise a dish "
                              "is free of it. Please add it to your profile so ordering is blocked safely, or tell me "
                              "a different restriction.")
            return
        if intent.action in ("unknown", "help") and self._food_with_rule(intent, combined):
            # Deterministic: "jain food, gluten free" is an order request whatever label the model chose (measured:
            # gpt-oss-20b returned "order" and "unknown" for the same text on different calls).
            intent = intent.model_copy(update={"action": "order"})
        handler = {
            "order": self.order, "set_quantity": self.set_quantity, "swap": self.swap, "remove": self.remove,
            "restrict": self.restrict, "cancel_order": self.cancel, "track_order": self.track,
            "show_cart": self.show_cart, "change_restaurant": self.change_restaurant,
        }.get(intent.action)
        if handler is None:
            await self.ask(s, CLARIFY_NO_TARGET, combined)
            return
        await handler(s, intent, combined)

    # ------------------------------------------------------------------ placing
    async def place(self, s: SessionState) -> None:
        cid = s.pending.get("reconfirmation_id") if s.state == "AWAITING_RECONFIRM" else s.pending.get("confirmation_id")
        if not cid:
            s.state = "IDLE"
            await self.say(s, "There is no order waiting for confirmation.")
            return
        out = await self.call("place_order", {"confirmation_id": cid})
        if out.code == TRANSPORT_ERROR:
            # Unknown outcome. place_order is idempotent per confirmation, so the same approval can be retried safely.
            await self.say(s, "I couldn't reach the ordering service, so I can't tell whether the order went through. "
                              "Reply 'yes' to retry; a retry never creates a second order.")
            return
        if out.ok and out.data["status"] == "PLACED":
            self.drop_confirmation(s)
            s.state = "PLACED"
            s.pending["last_order_id"] = out.data["order_id"]
            await self.emit({"type": "order", "order": out.data})
            await self.emit({"type": "cart", "cart": None})
            await self.say(s, templates.placed(out.data), kind="placed")
            return
        if out.ok and out.data["status"] == "RECONFIRMATION_REQUIRED":
            s.pending.pop("confirmation_id", None)
            s.pending["reconfirmation_id"] = out.data["reconfirmation_id"]
            s.state = "AWAITING_RECONFIRM"
            threshold = s.pending.get("threshold", 2000)
            await self.say(s, templates.reconfirm(out.data["total_inr"], threshold))
            return
        self.drop_confirmation(s)
        s.state = "IDLE"
        if out.code in ("CONFIRMATION_STALE", "CONFIRMATION_EXPIRED", "CONFIRMATION_INVALID"):
            await self.say(s, templates.error(out.code, "") + " Here is the updated preview.")
            await self.preview(s)
            return
        await self.say(s, templates.error(out.code or "", (out.error or {}).get("message", "The order could not be placed.")))

    async def preview(self, s: SessionState) -> bool:
        out = await self.call("preview_order", self.constraint_args(s))
        if not out.ok:
            s.state = "IDLE"
            await self.say(s, self.explain_error(out))
            return False
        s.pending["confirmation_id"] = out.data["confirmation_id"]
        s.pending["threshold"] = out.data["limits"]["high_value_threshold_inr"]
        s.state = "PREVIEWED"
        public = {k: v for k, v in out.data.items() if k != "confirmation_id"}
        await self.emit({"type": "preview", "preview": public})
        await self.say(s, templates.preview(out.data), kind="preview")
        return True

    def explain_error(self, out: ToolOutcome) -> str:
        err = out.error or {}
        if err.get("code") == "CONSTRAINT_CONFLICT":
            names = sorted(err.get("details", {}).get("lines", {}).keys())
            return ("Some items in your cart don't meet that restriction (" + ", ".join(names) +
                    "). Should I remove them? Say 'remove <item>' or choose something else.")
        return templates.error(err.get("code", ""), err.get("message", "That didn't work."))

    async def add_and_preview(self, s: SessionState, dish_id: str, quantity: int, replace: bool,
                              proposal: dict[str, Any] | None = None) -> None:
        # mode "set": asking for "3 butter chicken" while 2 are in the cart means 3, not 5.
        args = {"dish_id": dish_id, "quantity": quantity, "mode": "set", "replace_cart": replace, **self.constraint_args(s)}
        out = await self.call("add_to_cart", args)
        if not out.ok and out.code == "CART_RESTAURANT_MISMATCH" and proposal:
            cart = await self._cart()
            current = cart.data["restaurant"]["name"] if cart.ok and cart.data["restaurant"] else "another restaurant"
            s.pending["proposal"] = {**proposal, "replace": True}
            s.state = "PROPOSED"
            await self.say(s, templates.replace_cart_question(current, proposal))
            return
        if not out.ok:
            await self.say(s, self.explain_error(out))
            return
        s.pending["last_dish_id"] = dish_id
        await self.emit({"type": "cart", "cart": out.data})
        await self.preview(s)

    # ------------------------------------------------------------------ preference memory (G2)
    async def usual(self, s: SessionState) -> None:
        usual = await self.memory() if self.memory else None
        if not usual or not usual["items"]:
            await self.say(s, "I don't have a past order of yours to repeat yet. What would you like?")
            return
        cart = await self._cart()
        if cart.ok and cart.data["lines"] and cart.data["restaurant"]["restaurant_id"] != usual["restaurant_id"]:
            s.pending["proposal"] = {"usual": usual}
            s.state = "PROPOSED"
            await self.say(s, f"Your cart has items from {cart.data['restaurant']['name']}. Replace them with your usual "
                              f"from {usual['restaurant_name']} ({templates.item_list(usual['items'])})? Reply 'yes' or 'no'.")
            return
        await self.add_usual(s, usual, replace=not (cart.ok and cart.data["lines"]))

    async def add_usual(self, s: SessionState, usual: dict[str, Any], replace: bool) -> None:
        """Re-add the usual through add_to_cart, so every current rule applies; then the normal preview and 'yes'."""
        added, skipped, last = [], [], None
        for item in usual["items"]:
            # The first item that is accepted replaces the old cart; the rest join it.
            out = await self.call("add_to_cart", {"dish_id": item["dish_id"], "quantity": item["quantity"], "mode": "set",
                                                  "replace_cart": replace and not added, **self.constraint_args(s)})
            if out.ok:
                added.append(item)
                last = out
                s.pending["last_dish_id"] = item["dish_id"]
            else:
                skipped.append(f"{item['name']} ({self.explain_error(out).rstrip('.')})")
        times = usual["times_ordered"]
        intro = f"Your usual from {usual['restaurant_name']}" + (f", ordered {times} times" if times > 1 else "")
        if not added:
            await self.say(s, f"{intro} can't be ordered right now: " + "; ".join(skipped) + ". What else would you like?")
            return
        await self.emit({"type": "cart", "cart": last.data})
        note = f" I left out {'; '.join(skipped)}." if skipped else ""
        await self.say(s, f"{intro}: {templates.item_list(added)}.{note}")
        await self.preview(s)

    # ------------------------------------------------------------------ intents
    async def order(self, s: SessionState, intent: Intent, original: str) -> None:
        words = set((intent.dish_words or "").split())
        if intent.diet in ("veg", "jain") and words & MEAT_WORDS or intent.diet == "eggetarian" and words & (MEAT_WORDS - {"egg", "eggs"}):
            await self.ask(s, f"You said {intent.diet}, but '{intent.dish_words}' is not {intent.diet}. Which do you want?", original)
            return
        if intent.group_without_number and intent.quantity is None:
            await self.ask(s, "How many people should I order for?", original)
            return
        has_target = bool(intent.dish_words or intent.cuisine or intent.restaurant_name or intent.spice) or \
            self._food_with_rule(intent, original)
        if not has_target:
            await self.ask(s, CLARIFY_NO_TARGET, original)
            return
        qty = intent.quantity or 1
        cap = s.pending.get("constraints", {}).get("order_max_total_inr")
        if intent.append and await self.append_from_cart_restaurant(s, intent, qty):
            return
        search_args: dict[str, Any] = {
            "query": intent.dish_words, "cuisine": intent.cuisine, "spice": intent.spice,
            "max_item_price_inr": (cap // qty) if cap else None, **self.constraint_args(s, include_cap=False),
        }
        if intent.restaurant_name:
            name_out = await self.call("search_restaurants", {**search_args, "restaurant_name": intent.restaurant_name})
            if not name_out.ok:
                await self.say(s, self.explain_error(name_out))
                return
            data = name_out.data
            exact = [r for r in data["results"] if r["match_type"] == "name_exact"]
            if not exact:
                if data["excluded_summary"] and not data["name_suggestions"] and self._name_exists_unsafe(data):
                    await self.say(s, f"{intent.restaurant_name} has nothing that fits your profile right now.")
                    return
                sugg = [x["name"] for x in data["name_suggestions"][:3]]
                q = (f"I couldn't find a restaurant called '{intent.restaurant_name}' in {data['city']}."
                     + (f" Did you mean {', '.join(sugg)}?" if sugg else " Which restaurant or dish would you like?"))
                await self.ask(s, q, original if not sugg else "")
                return
            out = name_out
        else:
            out = await self.call("search_restaurants", search_args)
            if not out.ok:
                await self.say(s, self.explain_error(out))
                return
        data = out.data
        cap = effective_cap(cap, data["applied_constraints"].get("profile_budget_inr"))
        if data["ordering_blocked"]:
            await self.say(s, templates.error("ALLERGEN_UNVERIFIABLE", ""))
            return
        choice = None
        for r in data["results"]:
            for d in r["top_dishes"]:
                if cap is None or d["price_inr"] * qty <= cap:
                    choice = (r, d)
                    break
            if choice:
                break
        if choice is None:
            await self.refuse(s, intent, data, qty, cap)
            return
        r, d = choice
        proposal = {"dish_id": d["dish_id"], "name": d["name"], "price_inr": d["price_inr"],
                    "restaurant_name": r["name"], "quantity": qty}
        # An explicit "instead" replaces the cart; otherwise the dish is added and a cart from another restaurant is
        # never dropped without asking.
        await self.add_and_preview(s, d["dish_id"], qty, replace=intent.replace, proposal=proposal)

    async def append_from_cart_restaurant(self, s: SessionState, intent: Intent, qty: int) -> bool:
        """'Add a dessert': prefer a matching, orderable dish from the restaurant already in the cart."""
        cart = await self._cart()
        if not cart.ok or not cart.data["lines"]:
            return False
        menu = await self.call("get_menu", {"restaurant_id": cart.data["restaurant"]["restaurant_id"]})
        if not menu.ok:
            return False
        cap = cart.data["limits"].get("effective_order_cap_inr")
        session_cap = s.pending.get("constraints", {}).get("order_max_total_inr")
        cap = effective_cap(cap, session_cap)
        room = None if cap is None else cap - cart.data["total_inr"]
        words = [w for w in (intent.dish_words or "").lower().split() if w not in {"dessert", "desserts", "something"}]
        wants_dessert = "dessert" in (intent.dish_words or "") or intent.cuisine == "Desserts"
        same_cuisine = intent.cuisine is not None and menu.data["restaurant"]["cuisine"] == intent.cuisine
        in_cart = {ln["dish_id"] for ln in cart.data["lines"]}
        options = []
        for d in menu.data["dishes"]:
            name = d["name"].lower()
            relevant = (all(w.rstrip("s") in name for w in words) if words else (same_cuisine or wants_dessert and
                        menu.data["restaurant"]["cuisine"] == "Desserts"))
            if not d["orderable"] or d["dish_id"] in in_cart or not relevant:
                continue
            if room is not None and d["price_inr"] * qty > room:
                continue
            options.append(d)
        if not options:
            return False
        options.sort(key=lambda d: (-d["rating"], d["price_inr"], d["dish_id"]))
        await self.add_and_preview(s, options[0]["dish_id"], qty, replace=False)
        return True

    @staticmethod
    def _name_exists_unsafe(data: dict[str, Any]) -> bool:
        return bool(data.get("matched_unsafe"))

    async def refuse(self, s: SessionState, intent: Intent, data: dict[str, Any], qty: int, cap: int | None) -> None:
        target = intent.dish_words or (intent.cuisine and f"{intent.cuisine} food") or "that"
        excluded = data["excluded_summary"]
        budget = data["applied_constraints"].get("profile_budget_inr")
        if data["matched_unsafe"] and not data["results"]:
            first = data["matched_unsafe"][0]
            reason_bits = []
            for r in first["reasons"]:
                if r["code"] == "ALLERGEN":
                    reason_bits.append("lists " + ", ".join(r["details"].get("tokens", [])) + " (in your allergy list)")
                elif r["code"] == "DIET_VIOLATION":
                    reason_bits.append(f"is not allowed for a {r['details'].get('required', 'your')} diet")
            reason = f"I can't order {target}: {first['name']} {' and '.join(reason_bits) or 'does not meet your restrictions'}"
            reason += ", and so does every other match." if len(data["matched_unsafe"]) > 1 else "."
        elif data["results"] and cap is not None:
            which = "your profile budget" if budget is not None and cap == budget else "your limit"
            reason = f"{qty} × {target} would cost more than {which} of ₹{cap}."
        elif excluded.get("ETA_LIMIT_EXCEEDED"):
            reason = f"Nothing matching {target} can arrive in time."
        elif excluded.get("RESTAURANT_CLOSED") and len(excluded) == 1:
            reason = f"The restaurants that serve {target} are closed right now."
        else:
            reason = f"No restaurant in {data['city']} has {target} that fits your profile."
        alternative = await self.find_alternative(s, intent, qty, cap)
        if alternative:
            s.pending["proposal"] = alternative
            s.state = "PROPOSED"
        else:
            reason += " Tell me something else you'd like and I'll check it."
        await self.say(s, templates.refusal(reason, alternative))

    async def find_alternative(self, s: SessionState, intent: Intent, qty: int, cap: int | None) -> dict[str, Any] | None:
        """A related, safe option: the request without its blocked ingredient, then the same cuisine. No unrelated
        fallback: when nothing related fits, Genie says so instead of proposing a random dish."""
        searches: list[dict[str, Any]] = []
        words = (intent.dish_words or "").split()
        kept = [w for w in words if w not in INGREDIENT_WORDS]
        if kept and kept != words:
            searches.append({"query": " ".join(kept), "cuisine": intent.cuisine})
        if intent.cuisine:
            searches.append({"cuisine": intent.cuisine})
        for extra in searches:
            out = await self.call("search_restaurants", {**extra, "spice": intent.spice,
                                                         "max_item_price_inr": (cap // qty) if cap else None,
                                                         **self.constraint_args(s, include_cap=False)})
            if not out.ok:
                continue
            for r in out.data["results"]:
                for d in r["top_dishes"]:
                    if cap is None or d["price_inr"] * qty <= cap:
                        return {"dish_id": d["dish_id"], "name": d["name"], "price_inr": d["price_inr"],
                                "restaurant_name": r["name"], "quantity": qty}
        return None

    async def _cart(self) -> ToolOutcome:
        return await self.call("view_cart", {})

    def _resolve_line(self, s: SessionState, cart: dict[str, Any], referent: str | None) -> tuple[dict | None, str | None]:
        lines = cart["lines"]
        if not lines:
            return None, "Your cart is empty. What would you like to order?"
        if referent:
            words = [w for w in referent.lower().split() if w not in {"the", "a", "my", "it"}]
            ordinal = next((ORDINALS[w] for w in words if w in ORDINALS), None)
            if ordinal is not None and set(words) <= set(ORDINALS) | {"item", "one", "dish", "line", "thing"}:
                if -len(lines) <= ordinal < len(lines):  # "the second item" is the second cart line
                    return lines[ordinal], None
                word = next(w for w in words if w in ORDINALS)
                if len(lines) == 1:
                    return None, f"There is no {word} item: your cart has only {lines[0]['name']}. Nothing was changed."
                return None, (f"There is no {word} item: your cart has {len(lines)} items "
                              f"({', '.join(ln['name'] for ln in lines)}). Nothing was changed. Which one do you mean?")
            matches = [ln for ln in lines if all(w in ln["name"].lower() for w in words)]
            if len(matches) == 1:
                return matches[0], None
            names = ", ".join(ln["name"] for ln in lines)
            if not matches:
                return None, f"I don't see '{referent}' in your cart ({names}). Which item do you mean?"
            return None, f"Several items match '{referent}' ({', '.join(m['name'] for m in matches)}). Which one?"
        if len(lines) == 1:
            return lines[0], None
        last = s.pending.get("last_dish_id")
        for ln in lines:
            if ln["dish_id"] == last:
                return ln, None
        return None, f"Which item do you mean: {', '.join(ln['name'] for ln in lines)}?"

    async def set_quantity(self, s: SessionState, intent: Intent, original: str) -> None:
        cart = await self._cart()
        if not cart.ok:
            await self.say(s, self.explain_error(cart))
            return
        if not cart.data["lines"]:
            if intent.dish_words or intent.cuisine or intent.restaurant_name or intent.spice:
                await self.order(s, intent.model_copy(update={"action": "order"}), original)
            else:
                await self.ask(s, f"What should I order for {intent.quantity}? Tell me a dish or a cuisine.", original)
            return
        line, question = self._resolve_line(s, cart.data, intent.referent)
        if line is None:
            await self.ask(s, question or CLARIFY_NO_TARGET, original)
            return
        out = await self.call("add_to_cart", {"dish_id": line["dish_id"], "quantity": intent.quantity, "mode": "set",
                                              **self.constraint_args(s)})
        if not out.ok:
            await self.say(s, self.explain_error(out))
            return
        await self.emit({"type": "cart", "cart": out.data})
        await self.preview(s)

    async def swap(self, s: SessionState, intent: Intent, original: str, cheaper: bool = False) -> None:
        cart = await self._cart()
        if not cart.ok:
            await self.say(s, self.explain_error(cart))
            return
        line, question = self._resolve_line(s, cart.data, intent.referent)
        if line is None:
            await self.ask(s, question or CLARIFY_NO_TARGET, original)
            return
        menu = await self.call("get_menu", {"restaurant_id": cart.data["restaurant"]["restaurant_id"]})
        if not menu.ok:
            await self.say(s, self.explain_error(menu))
            return
        current = next((d for d in menu.data["dishes"] if d["dish_id"] == line["dish_id"]), None)
        cur_spice = current["spice_level"] if current else 0
        def affinity(d: dict[str, Any]) -> tuple[int, int]:
            same_base = current is not None and d["base_name"] == current["base_name"]
            same_type = current is not None and d["veg_type"] == current["veg_type"]
            return (0 if same_base else 1, 0 if same_type else 1)

        options = [d for d in menu.data["dishes"] if d["orderable"] and d["dish_id"] != line["dish_id"]]
        if cheaper:  # same restaurant, strictly cheaper, closest kind of dish first, then rating
            options = [d for d in options if d["price_inr"] < line["unit_price_inr"]]
            options.sort(key=lambda d: (*affinity(d), -d["rating"], -d["price_inr"], d["dish_id"]))
        elif intent.spice_relative == "less":
            options = [d for d in options if d["spice_level"] < cur_spice]
            options.sort(key=lambda d: (*affinity(d), cur_spice - d["spice_level"], -d["rating"],
                                        abs(d["price_inr"] - line["unit_price_inr"]), d["dish_id"]))
        elif intent.spice_relative == "more":
            options = [d for d in options if d["spice_level"] > cur_spice]
            options.sort(key=lambda d: (*affinity(d), d["spice_level"] - cur_spice, -d["rating"],
                                        abs(d["price_inr"] - line["unit_price_inr"]), d["dish_id"]))
        else:  # a plain swap means "something different"
            options = [d for d in options if current is None or d["base_name"] != current["base_name"]]
            options.sort(key=lambda d: (affinity(d)[1], -d["rating"], abs(d["price_inr"] - line["unit_price_inr"]), d["dish_id"]))
        if not options:
            what = f"cheaper than {line['name']} (₹{line['unit_price_inr']})" if cheaper else \
                f"a suitable replacement for {line['name']}"
            await self.say(s, f"I couldn't find {what} at this restaurant that fits your profile.")
            return
        new = options[0]
        removed = await self.call("add_to_cart", {"dish_id": line["dish_id"], "quantity": 0, "mode": "set"})
        if not removed.ok:
            await self.say(s, self.explain_error(removed))
            return
        added = await self.call("add_to_cart", {"dish_id": new["dish_id"], "quantity": line["quantity"], "mode": "add",
                                                **self.constraint_args(s)})
        if not added.ok:
            await self.call("add_to_cart", {"dish_id": line["dish_id"], "quantity": line["quantity"], "mode": "set"})
            await self.say(s, self.explain_error(added) + f" I kept {line['name']}.")
            return
        s.pending["last_dish_id"] = new["dish_id"]
        await self.emit({"type": "cart", "cart": added.data})
        if cheaper:
            await self.say(s, f"Swapped {line['name']} (₹{line['unit_price_inr']}) for {new['name']} "
                              f"(₹{new['price_inr']}).")
        else:
            await self.say(s, f"Swapped {line['name']} (spice {cur_spice}) for {new['name']} "
                              f"(spice {new['spice_level']}).")
        await self.preview(s)

    async def remove(self, s: SessionState, intent: Intent, original: str) -> None:
        cart = await self._cart()
        if not cart.ok:
            await self.say(s, self.explain_error(cart))
            return
        line, question = self._resolve_line(s, cart.data, intent.referent)
        if line is None:
            await self.ask(s, question or CLARIFY_NO_TARGET, "")
            return
        out = await self.call("add_to_cart", {"dish_id": line["dish_id"], "quantity": 0, "mode": "set"})
        if not out.ok:
            await self.say(s, self.explain_error(out))
            return
        await self.emit({"type": "cart", "cart": out.data})
        if not out.data["lines"]:
            await self.say(s, f"Removed {line['name']}. Your cart is now empty.")
            return
        await self.say(s, f"Removed {line['name']}.")
        await self.preview(s)

    @staticmethod
    def _food_with_rule(intent: Intent, text: str) -> bool:
        """The message names food or a meal and gives a diet, allergy or budget rule. The meal word is checked
        deterministically too: live models often leave the flag unset for "jain food"."""
        lowered = text.lower()
        meal = intent.meal_word or bool(MEAL_WORDS.search(lowered) or FOOD_HINT.search(lowered))
        return meal and bool(intent.diet or intent.allergens or intent.order_max_total_inr)

    async def restrict(self, s: SessionState, intent: Intent, original: str) -> None:
        cart = await self._cart()
        if cart.ok and cart.data["lines"]:
            await self.preview(s)
            return
        if self._food_with_rule(intent, original):  # empty cart + "jain food, gluten free" -> search, don't stall
            await self.order(s, intent.model_copy(update={"action": "order"}), original)
            return
        c = s.pending.get("constraints", {})
        parts = []
        if c.get("extra_allergens"):
            parts.append("avoid " + ", ".join(c["extra_allergens"]))
        if c.get("diet"):
            parts.append(f"keep it {c['diet']}")
        if c.get("order_max_total_inr"):
            parts.append(f"stay within ₹{c['order_max_total_inr']}")
        if c.get("max_eta_minutes"):
            parts.append(f"arrive within {c['max_eta_minutes']} minutes")
        await self.say(s, ("Noted: I'll " + ", ".join(parts) + ". " if parts else "") + CLARIFY_NO_TARGET)

    async def cancel(self, s: SessionState, intent: Intent, original: str) -> None:
        order_id = s.pending.get("last_order_id")
        if not order_id:
            await self.say(s, "I don't have an order from this chat to cancel.")
            return
        out = await self.call("cancel_order", {"order_id": order_id})
        await self.say(s, "Your order is cancelled." if out.ok else self.explain_error(out))

    async def track(self, s: SessionState, intent: Intent, original: str) -> None:
        order_id = s.pending.get("last_order_id")
        if not order_id:
            await self.say(s, "I don't have an order from this chat to track.")
            return
        out = await self.call("track_order", {"order_id": order_id})
        await self.say(s, templates.tracking(out.data) if out.ok else self.explain_error(out))

    async def change_restaurant(self, s: SessionState, intent: Intent, original: str) -> None:
        """Offer the same main dish from the best other restaurant; the cart is replaced only after a 'yes'."""
        cart = await self._cart()
        if not cart.ok or not cart.data["lines"]:
            await self.ask(s, "Your cart is empty. What would you like, and from where?", "")
            return
        current_id = cart.data["restaurant"]["restaurant_id"]
        line = max(cart.data["lines"], key=lambda ln: ln["line_total_inr"])
        base = line["name"].split(" (")[0].lower()
        cap = effective_cap(cart.data["limits"].get("effective_order_cap_inr"),
                            s.pending.get("constraints", {}).get("order_max_total_inr"))
        out = await self.call("search_restaurants", {"query": base, **self.constraint_args(s, include_cap=False),
                                                     "max_item_price_inr": (cap // line["quantity"]) if cap else None})
        if not out.ok:
            await self.say(s, self.explain_error(out))
            return
        for r in out.data["results"]:
            if r["restaurant_id"] == current_id:
                continue
            d = r["top_dishes"][0]
            proposal = {"dish_id": d["dish_id"], "name": d["name"], "price_inr": d["price_inr"],
                        "restaurant_name": r["name"], "quantity": line["quantity"], "replace": True}
            s.pending["proposal"] = proposal
            s.state = "PROPOSED"
            await self.say(s, templates.replace_cart_question(cart.data["restaurant"]["name"], proposal))
            return
        await self.say(s, f"No other restaurant has {base} that fits your restrictions. Your cart is unchanged.")

    async def quick_route(self, s: SessionState, text: str) -> bool:
        """Follow-ups whose meaning is fixed, answered from the cart without the model (phrase sweep, 27 Dec: the
        rule-based extractor searched for dishes named "one", "what final price" and "cancel that")."""
        t = text.strip().lower()
        if PRICE_RE.search(t):
            s.pending.pop("clarify_text", None)
            cart = await self._cart()
            if cart.ok and cart.data["lines"]:
                await self.preview(s)  # the preview is the authoritative total: items, fees, payable
            else:
                s.state = "IDLE"
                await self.say(s, "Your cart is empty, so there is no price yet. What would you like to eat?")
            return True
        if ANOTHER_RE.match(t):
            cart = await self._cart()
            if not cart.ok or not cart.data["lines"]:
                return False  # nothing to add to: let the normal path ask what they want
            s.pending.pop("clarify_text", None)
            s.state = "IDLE"
            lines = cart.data["lines"]
            if len(lines) > 1:
                names = ", ".join(ln["name"] for ln in lines)
                await self.ask(s, f"One more of which item: {names}?", "")
                return True
            await self.set_quantity(s, Intent(action="set_quantity", quantity=min(lines[0]["quantity"] + 1,
                                                                                    MAX_QUANTITY)), text)
            return True
        if CHEAPER_RE.search(t) and not re.search(r"\d", t):  # "under 200" is a budget, handled by the model path
            cart = await self._cart()
            if not cart.ok or not cart.data["lines"]:
                return False
            s.pending.pop("clarify_text", None)
            s.state = "IDLE"
            await self.swap(s, Intent(action="swap"), text, cheaper=True)
            return True
        if DROP_RE.match(t):
            s.pending.pop("clarify_text", None)
            if s.state == "PLACED" and t.startswith("cancel"):
                s.state = "IDLE"
                await self.cancel(s, Intent(action="cancel_order"), text)
                return True
            if s.state == "PLACED":  # never cancel a placed order on a vague phrase, and never pretend it isn't placed
                await self.say(s, "Your order is already placed. Say 'cancel my order' and I'll cancel it, if the "
                                  "restaurant hasn't started preparing it.")
                return True
            s.state = "IDLE"
            order_id = s.pending.get("last_order_id")
            if order_id:  # an earlier order from this chat may still be live: say so, never cancel on a vague phrase
                out = await self.call("track_order", {"order_id": order_id})
                if out.ok and out.data.get("status") not in ("CANCELLED", "DELIVERED"):
                    await self.say(s, "Nothing new will be ordered. Your earlier order from this chat is still active; "
                                      "say 'cancel my order' if you want to cancel it.")
                    return True
            await self.say(s, "Okay, nothing will be ordered. Tell me what you'd like instead.")
            return True
        return False

    async def show_cart(self, s: SessionState, intent: Intent, original: str) -> None:
        out = await self._cart()
        if out.ok:
            await self.emit({"type": "cart", "cart": out.data})
        await self.say(s, templates.cart_summary(out.data) if out.ok else self.explain_error(out))
