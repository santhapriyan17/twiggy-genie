"""FakeLLM: a deterministic, rule-based intent extractor. Used by tests and the reproducible eval baseline.

It reads only the latest user turn (the agent passes a combined text when it is resolving a clarification).
"""

from __future__ import annotations

import asyncio
import re
import time

from pydantic import ValidationError

from app.domain.vocab import CUISINE_SYNONYMS
from app.genie.intent import MAX_QUANTITY, Intent
from app.llm.base import ChatTurn, LLMError, LLMResult

NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
                "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "a couple of": 2, "a dozen": 12}
_NUM = r"(\d{1,3}|" + "|".join(sorted(NUMBER_WORDS, key=len, reverse=True)) + r")"
FILLER = {"a", "an", "the", "some", "something", "me", "i", "i'm", "im", "am", "want", "would", "like", "get", "order",
          "please", "that", "which", "arrives", "arrive", "deliver", "delivered", "light", "nice", "good", "tasty",
          "food", "foods", "meal", "lunch", "dinner", "breakfast", "snack", "for", "with", "and", "to", "can", "you",
          "could", "it", "of", "my", "is", "are", "be", "in", "on", "whatever", "they", "recommend", "something's",
          "anything", "give", "need", "hungry", "find", "show", "us", "we", "just", "really", "very", "also", "now",
          "today", "tonight", "dish", "item", "items", "actually", "hey", "hi", "hello", "thanks", "thank", "okay",
          "ok", "yes", "veg", "vegetarian", "jain", "eggetarian", "non", "nonveg", "free", "allergic", "allergy",
          "spicy", "hot", "mild", "medium", "less", "more", "extra", "office", "team", "everyone", "family", "party",
          "minutes", "minute", "mins", "min", "under", "below", "within", "budget", "rs", "inr", "rupees", "make",
          "spicier", "milder", "hotter", "so", "not", "cart", "too", "side"}
MEAL_WORDS = re.compile(r"\b(lunch|dinner|breakfast|food|meal|snack|something to eat)\b")
# A count of more than MAX_QUANTITY: a number at the start or after an ordering word, followed by a food word
# ("order 500 dosas", "for 60 people"). Budgets ("under 500"), times ("in 45 minutes"), prices ("500 rupees") and
# restaurant names ("Urban Darbar 110 thali") are not counts.
TOO_MANY = re.compile(r"(?:^|\b(?:order|get|want|need|send|deliver|book|buy|bring|me|for|make it|add|bhejo)\s+)"
                      r"(\d{2,6})\s+(?!minutes?\b|mins?\b|min\b|rs\b|rupees?\b|inr\b|bucks\b|km\b|stars?\b|worth\b|"
                      r"ke\b|ka\b|ki\b|tak\b|se\b|mein\b)[a-z]")  # Hinglish: "250 ke andar" = within 250


def quantity_over_limit(text: str) -> int | None:
    """Deterministic: the first count above MAX_QUANTITY the user asked for, or None."""
    for m in TOO_MANY.finditer(text.lower()):
        n = int(m.group(1))
        if n > MAX_QUANTITY:
            return n
    return None


def _num(token: str) -> int | None:
    token = token.strip().lower()
    if token.isdigit():
        return int(token)
    return NUMBER_WORDS.get(token)


def extract(text: str) -> Intent:
    raw = text.strip()
    t = " " + re.sub(r"[^\w₹' ]+", " ", raw.lower().replace("’", "'")) + " "
    t = re.sub(r"\s+", " ", t)
    spans: list[str] = []
    data: dict = {"allergens": []}

    def take(pattern: str) -> re.Match | None:
        nonlocal t
        m = re.search(pattern, t)
        if m:
            spans.append(m.group(0))
            t = t[: m.start()] + " " + t[m.end():]
        return m

    # restaurant name: "from <Name>" up to a comma / 'whatever' / end (taken from the original casing)
    m = re.search(r"\bfrom\s+([A-Za-z][A-Za-z0-9' ]{1,60}?)(?=\s*(,|\bwhatever\b|\bplease\b|\band\b|$))", raw, re.IGNORECASE)
    if m:
        data["restaurant_name"] = m.group(1).strip()
        take(r"\bfrom\s+" + re.escape(m.group(1).strip().lower()))

    # loosening requests
    if re.search(r"\b(fine with|ok with|okay with|ignore my|i can eat|allow|don'?t worry about)\b", t):
        data["loosen_request"] = True

    # ETA: "in 30 minutes", "within 30 min", "under 30 mins"
    m = take(r"\b(?:in|within|under|before|less than)\s+(\d{1,3})\s*(?:minutes|minute|mins|min)\b")
    if m:
        data["max_eta_minutes"] = int(m.group(1))

    # price: "under 300", "below ₹300", "less than 300", "within 300", "max 300", "budget 300"
    m = take(r"\b(?:under|below|less than|within|max|maximum|upto|up to|budget(?: of| to)?|(?:reduce|lower|cut) (?:the |my )?budget to)\s*(?:rs\.?|inr|₹)?\s*(\d{2,6})\b(?!\s*(?:minutes|min))")
    if m:
        data["order_max_total_inr"] = int(m.group(1))
    else:
        m = take(r"(?:₹|rs\.?\s*)(\d{2,6})\b")
        if m:
            data["order_max_total_inr"] = int(m.group(1))

    # allergens and exclusions
    allergen_patterns = [
        r"\ballergic to ([a-z ]+?)(?=\s(?:and|but|so|please|i|under|in|for)\b|$)",
        r"\b([a-z]+(?: [a-z]+)?) allergy\b",
        r"\b(?:no|without|avoid|exclude|zero)\s+(?!thanks\b|thank\b|need\b|problem\b)([a-z]+(?: nuts?)?)\b",
        r"\b([a-z]+)[ -]free\b",
    ]
    for pat in allergen_patterns:
        while True:
            m = take(pat)
            if not m:
                break
            term = m.group(1).strip()
            for part in re.split(r"\s+and\s+|,", term):
                part = part.strip()
                if part and part not in {"spicy", "onion garlic"}:
                    data["allergens"].append(part)

    # diet
    if re.search(r"\bjain\b", t):
        data["diet"] = "jain"
    elif re.search(r"\beggetarian\b", t):
        data["diet"] = "eggetarian"
    elif re.search(r"\b(vegetarian|veg)\b", t) and not re.search(r"\bnon[ -]?(veg|vegetarian)\b", t):
        data["diet"] = "veg"

    # spice
    if re.search(r"\b(less spicy|milder|not so spicy|less hot)\b", t):
        data["spice_relative"] = "less"
    elif re.search(r"\b(more spicy|spicier|hotter)\b", t):
        data["spice_relative"] = "more"
    elif re.search(r"\b(very|extra|super) (spicy|hot)\b", t):
        data["spice"] = "very_spicy"
    elif re.search(r"\b(not spicy|mild|no spice)\b", t):
        data["spice"] = "mild"
    elif re.search(r"\b(spicy|hot)\b", t):
        data["spice"] = "spicy"
    elif re.search(r"\bmedium spic", t):
        data["spice"] = "medium"

    # "add a dessert", "also a lassi", "and another naan": append to the current cart instead of starting over
    append_re = r"\b(add|also|plus|along with)\b|\banother\b(?!\s+restaurant)"
    if re.search(append_re, t):
        data["append"] = True
        t = re.sub(append_re, " ", t)

    if re.search(r"\b(instead|rather)\b", t):
        data["replace"] = True
        t = re.sub(r"\b(instead|rather)\b", " ", t)

    # actions that refer to cart contents
    action = None
    if re.search(r"\b(change|switch)\s+(?:the\s+)?restaurant\b|\b(different|another|other)\s+restaurant\b", t):
        action = "change_restaurant"
        t = re.sub(r"\b(change|switch|different|another|other)\s+(?:the\s+)?restaurant\b", " ", t)
    elif re.search(r"\b(cancel|call off)\b.*\border\b", t) and not re.search(r"\bdon'?t\b", t):
        action = "cancel_order"
    elif re.search(r"\b(track|where is|status of|status)\b.*\b(order|food)\b", t) or re.search(r"\bwhere is my\b", t):
        action = "track_order"
    elif re.search(r"\b(show|view|what'?s in|see)\b.*\bcart\b", t):
        action = "show_cart"
    m = re.search(r"\bmake (?:it|that|them|the ([a-z ]+?))\s+" + _NUM + r"\b", t)
    if action is None and m:
        action = "set_quantity"
        data["quantity"] = _num(m.group(2))
        if m.group(1):
            data["referent"] = m.group(1).strip()
        spans.append(m.group(0))
        t = t.replace(m.group(0), " ")
    m = re.search(r"\b(?:swap|replace|change|switch)\s+(?:the\s+)?([a-z ]+?)(?:\s+(?:with|for|to)\b|$)", t)
    if action is None and m:
        action = "swap"
        data["referent"] = m.group(1).strip()
        t = t.replace(m.group(0), " ")
    m = re.search(r"\b(?:remove|delete|drop|take out)\s+(?:the\s+)?([a-z ]+?)(?=\s*(?:from|please|$))", t)
    if action is None and m:
        action = "remove"
        data["referent"] = m.group(1).strip()
        t = t.replace(m.group(0), " ")

    # quantity
    if "quantity" not in data:
        m = take(r"\bfor\s+" + _NUM + r"(?:\s+people|\s+persons)?\b")
        if m:
            data["quantity"] = _num(m.group(1))
        else:
            m = re.search(r"(?:^|\s)" + _NUM + r"\s+(?!minutes|mins|min\b)([a-z]+)", t)
            if m and _num(m.group(1)) is not None and not re.search(r"(under|below|within|in)\s+" + re.escape(m.group(1)), t):
                data["quantity"] = _num(m.group(1))
                t = t.replace(m.group(0), " " + m.group(2), 1)
    if "quantity" not in data and re.search(r"\bfor (the )?(office|team|everyone|my team|the party|family|all of us)\b", t):
        data["group_without_number"] = True

    # cuisine
    for phrase in sorted(CUISINE_SYNONYMS, key=len, reverse=True):
        if re.search(r"\b" + re.escape(phrase) + r"\b", t):
            data.setdefault("cuisine", CUISINE_SYNONYMS[phrase])
            if phrase not in {"biryani"}:
                t = re.sub(r"\b" + re.escape(phrase) + r"\b", " ", t)

    if MEAL_WORDS.search(" " + raw.lower() + " "):
        data["meal_word"] = True

    # "make it less spicy" / "something milder" with no other action refers to the current cart line
    if action is None and data.get("spice_relative"):
        action = "swap"

    # remaining food words
    words = [w for w in re.findall(r"[a-z]+", t) if w not in FILLER and len(w) > 1]
    if words and action in (None, "order"):
        data["dish_words"] = " ".join(words)
        if data.get("cuisine") == "Biryani" and "biryani" in words and len(words) > 1:
            data.pop("cuisine")  # "chicken biryani" is a dish, not a cuisine request
        elif data.get("cuisine") == "Biryani" and words == ["biryani"]:
            data.pop("dish_words")

    if action is None:
        has_target = any(k in data for k in ("dish_words", "cuisine", "restaurant_name", "spice")) or (
            data.get("meal_word") and any(k in data for k in ("diet", "allergens", "order_max_total_inr"))
            and (data.get("diet") or data["allergens"] or data.get("order_max_total_inr")))
        if has_target:
            action = "order"
        elif data["allergens"] or data.get("diet") or data.get("order_max_total_inr") or data.get("max_eta_minutes") \
                or data.get("loosen_request"):
            action = "restrict"
        elif data.get("meal_word") or re.search(r"\b(order|hungry|want|get me|something)\b", " " + raw.lower() + " "):
            action = "order"
        else:
            action = "unknown"
    if data.get("loosen_request"):
        action = "restrict"
        data.pop("dish_words", None)
    data["action"] = action
    data["allergens"] = data["allergens"][:10]
    return Intent.model_validate(data)


class FakeLLM:
    provider = "fake"
    model = "fake-rules-v1"

    def __init__(self, delay_ms: int = 0) -> None:
        self.delay_ms = delay_ms  # simulated model latency (concurrency tests only)

    async def extract_intent(self, turns: list[ChatTurn]) -> LLMResult:
        start = time.perf_counter()
        if self.delay_ms:
            await asyncio.sleep(self.delay_ms / 1000)
        last_user = next((t.text for t in reversed(turns) if t.role == "user"), "")
        try:
            intent = extract(last_user)
        except ValidationError as exc:  # e.g. "order 500 dosas": out of the Intent bounds -> a handled error
            raise LLMError("rule-based extractor produced an out-of-bounds intent", "invalid_output") from exc
        return LLMResult(intent, self.provider, self.model, 0, 0, (time.perf_counter() - start) * 1000)
