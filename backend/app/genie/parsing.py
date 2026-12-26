"""Deterministic approval parsing used while a preview is pending. The LLM is never consulted here.

AFFIRM    only approval words ("yes", "confirm", "yes, confirm the exact cart", "place it", ...)
NEGATIVE  refusal without a change ("no", "don't place the order", "cancel", "stop")
MODIFY    any change or new request, including approvals with a change ("yes, but remove the starter",
          "actually, no dairy", "make it two"). The pending confirmation is NOT consumed.
AMBIGUOUS hedges, mixed signals or a question without a change ("maybe", "yes no", "what is the total?");
          Genie asks again and the preview stays pending.
"""

from __future__ import annotations

import re

AFFIRM = "AFFIRM"
NEGATIVE = "NEGATIVE"
MODIFY = "MODIFY"
AMBIGUOUS = "AMBIGUOUS"

_AFFIRM_WORDS = frozenset({
    "yes", "y", "yeah", "yep", "yup", "ya", "haan", "ha", "ok", "okay", "sure", "confirm", "confirmed", "please",
    "go", "ahead", "place", "it", "the", "order", "do", "proceed", "exact", "cart", "this", "that", "correct",
    "absolutely", "definitely", "now", "again", "i", "approve", "approved", "looks", "good", "fine", "perfect",
})
_YES_WORDS = frozenset({"yes", "y", "yeah", "yep", "yup", "ya", "haan", "ok", "okay", "sure", "confirm", "confirmed",
                        "approve", "approved", "absolutely", "definitely", "correct"})
_AFFIRM_ANCHORS = _YES_WORDS | {"proceed", "place", "ahead", "do"}
_NEGATIVE_RE = re.compile(
    r"\b(no|nope|nah|don'?t|do not|cancel|stop|wait|hold on|not now|never mind|nevermind|abort|dont)\b")
_HEDGE_RE = re.compile(r"\b(maybe|perhaps|not sure|unsure|i guess|probably|hmm+|um+|idk)\b")
_MODIFY_RE = re.compile(
    r"\b(but|remove|add|change|make it|swap|replace|instead|without|except|also|another|more|less|extra|switch|"
    r"increase|decrease|only|minus|plus|update|different)\b")
_QUESTION_RE = re.compile(r"^(what|whats|what's|how|when|why|which|who|is|are|does|do i|can i|will|where)\b")
_NO_ITEM_RE = re.compile(r"(^|\b)(actually[, ]*)?no\s+(?!thanks?\b|thank you\b|please\b|need\b|way\b|dont\b|don'?t\b)[a-z]")


def _clean(text: str) -> str:
    t = text.casefold().replace("’", "'")
    t = re.sub(r"[^a-z0-9' ]+", " ", t)
    return " ".join(t.split())


def classify(text: str) -> str:
    is_question = text.strip().endswith("?")
    t = _clean(text)
    if not t:
        return AMBIGUOUS
    words = t.split()
    if _NO_ITEM_RE.search(t) or _MODIFY_RE.search(t):
        return MODIFY
    has_neg = bool(_NEGATIVE_RE.search(t))
    affirm_only = all(w in _AFFIRM_WORDS for w in words) and any(w in _AFFIRM_ANCHORS for w in words)
    if _HEDGE_RE.search(t):
        return AMBIGUOUS
    if has_neg and any(w in _YES_WORDS for w in words):
        return AMBIGUOUS
    if has_neg:
        return NEGATIVE
    if affirm_only:
        return AFFIRM
    if is_question or _QUESTION_RE.match(t):
        return AMBIGUOUS
    return MODIFY
