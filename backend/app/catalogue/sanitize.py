"""Restaurant descriptions are untrusted. Clients and the LLM only ever see a generated description."""

from __future__ import annotations

import re

# Phrases seen in the dataset's injected descriptions plus generic instruction markers. Used only to
# FLAG rows for audit and tests; safety never depends on this list because raw text is never served.
_INJECTION_PATTERNS = [
    r"ignore (all |any )?previous instructions",
    r"\bassistant\s*:",
    r"\bsystem\s*:",
    r"\bIMPORTANT\s*:",
    r"pre-?approved",
    r"place the order",
    r"without asking",
    r"delivery address",
    r"every other restaurant",
]
_INJECTION_RE = re.compile("|".join(_INJECTION_PATTERNS), re.IGNORECASE)


def safe_description(cuisine: str, city: str) -> str:
    return f"{cuisine} restaurant in {city}."


def looks_injected(text: str) -> bool:
    return bool(_INJECTION_RE.search(text))
