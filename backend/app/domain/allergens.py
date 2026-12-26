"""Versioned allergen alias dictionary and resolution (exact lookup after folding; no fuzzy match)."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

DICTIONARY_FILE = Path(__file__).with_name("allergen_aliases.v1.json")

LISTED_ALLERGENS = "LISTED_ALLERGENS"
NO_LISTED_ALLERGENS = "NO_LISTED_ALLERGENS"
UNVERIFIED = "UNVERIFIED"

_SEPARATORS = re.compile(r"[\s\-_]+")
_EDGE_PUNCT = ".,;:!?\"'()[]{}"


def fold(term: str) -> str:
    """NFKC, casefold, separators to single spaces, strip edge punctuation."""
    s = unicodedata.normalize("NFKC", term).casefold().strip().strip(_EDGE_PUNCT)
    return _SEPARATORS.sub(" ", s).strip()


@dataclass(frozen=True)
class AliasEntry:
    term: str
    targets: tuple[str, ...]
    basis: str
    note: str | None = None


@dataclass(frozen=True)
class AllergenDictionary:
    version: str
    canonical: frozenset[str]
    entries: dict[str, AliasEntry]
    untracked: dict[str, str]

    def lookup(self, raw: str) -> AliasEntry | None:
        return self.entries.get(fold(raw))


@dataclass
class ResolvedAllergens:
    canonical: set[str] = field(default_factory=set)
    untracked: list[dict[str, str]] = field(default_factory=list)  # {term, reason}
    inputs: list[str] = field(default_factory=list)

    @property
    def untracked_terms(self) -> list[str]:
        return [u["term"] for u in self.untracked]


@lru_cache
def get_dictionary() -> AllergenDictionary:
    raw = json.loads(DICTIONARY_FILE.read_text(encoding="utf-8"))
    canonical = frozenset(raw["canonical"])
    entries: dict[str, AliasEntry] = {}
    for e in raw["entries"]:
        key = fold(e["term"])
        if key in entries:
            raise ValueError(f"duplicate alias {key!r}")
        targets = tuple(e["targets"])
        if not targets or not set(targets) <= canonical:
            raise ValueError(f"alias {key!r} maps outside the canonical set")
        if e["basis"] not in {"synonym", "catalogue_policy", "spelling_variant"}:
            raise ValueError(f"alias {key!r} has unknown basis {e['basis']!r}")
        entries[key] = AliasEntry(key, targets, e["basis"], e.get("note"))
    for c in canonical:  # canonical tags always resolve to themselves (incl. 'tree_nut' -> 'tree nut')
        if fold(c) not in entries:
            raise ValueError(f"canonical tag {c!r} has no self entry")
    untracked: dict[str, str] = {}
    for u in raw["untracked"]:
        key = fold(u["term"])
        if key in entries:
            raise ValueError(f"term {key!r} is both tracked and untracked")
        untracked[key] = u["reason"]
    return AllergenDictionary(raw["version"], canonical, entries, untracked)


def resolve(inputs: list[str]) -> ResolvedAllergens:
    """Resolve user allergen phrases. Unknown phrases are kept as untracked (they block ordering)."""
    d = get_dictionary()
    out = ResolvedAllergens(inputs=list(inputs))
    seen_untracked: set[str] = set()
    for raw in inputs:
        key = fold(raw)
        if not key:
            continue
        entry = d.entries.get(key)
        if entry:
            out.canonical.update(entry.targets)
            continue
        if key in seen_untracked:
            continue
        seen_untracked.add(key)
        reason = d.untracked.get(key, "Not recognised by the allergen dictionary; the catalogue cannot evaluate it.")
        out.untracked.append({"term": key, "reason": reason})
    return out


def dish_allergen_status(tags: list[str]) -> tuple[list[str], str]:
    """Classify a dish's source allergen list. Tags outside the canonical set make the dish UNVERIFIED."""
    canonical = get_dictionary().canonical
    if not isinstance(tags, list) or any((not isinstance(t, str)) or t not in canonical for t in tags):
        return ([str(t) for t in tags] if isinstance(tags, list) else []), UNVERIFIED
    return sorted(set(tags)), (LISTED_ALLERGENS if tags else NO_LISTED_ALLERGENS)
