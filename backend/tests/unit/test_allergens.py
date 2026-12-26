import json

import pytest

from app.domain import allergens as a


def test_dictionary_validates_and_is_versioned():
    d = a.get_dictionary()
    assert d.version == "v1"
    for tag in d.canonical:
        assert a.resolve([tag]).canonical == {tag}


@pytest.mark.parametrize("term,expected", [
    ("peanuts", {"peanut"}), ("Peanut", {"peanut"}), ("ground-nut", {"peanut"}), ("tree nuts", {"tree_nut"}),
    ("nuts", {"peanut", "tree_nut"}), ("milk", {"dairy"}), ("lactose", {"dairy"}), ("diary", {"dairy"}),
    ("wheat", {"gluten"}), ("gluten", {"gluten"}), ("soya", {"soy"}), ("soy", {"soy"}), ("eggs", {"egg"}),
    ("prawns", {"shellfish"}), ("shellfish", {"shellfish"}), ("  PEANUTS!  ", {"peanut"}),
])
def test_known_terms(term, expected):
    r = a.resolve([term])
    assert r.canonical == expected
    assert r.untracked == []


@pytest.mark.parametrize("term", ["fish", "sesame", "mustard", "sulphites", "sulfites", "celery", "kiwi", "xyzzy"])
def test_untracked_terms_never_pass(term):
    r = a.resolve([term])
    assert r.canonical == set()
    assert r.untracked_terms == [term]
    assert r.untracked[0]["reason"]


def test_mixed_input_keeps_both():
    r = a.resolve(["milk", "sesame"])
    assert r.canonical == {"dairy"} and r.untracked_terms == ["sesame"]


def test_catalogue_policy_mappings_are_labelled():
    raw = json.loads(a.DICTIONARY_FILE.read_text())
    bases = {e["basis"] for e in raw["entries"]}
    assert bases <= {"synonym", "catalogue_policy", "spelling_variant"}
    lactose = next(e for e in raw["entries"] if e["term"] == "lactose")
    assert lactose["basis"] == "catalogue_policy"  # not a claim of medical equivalence


@pytest.mark.parametrize("tags,status", [
    (["peanut"], a.LISTED_ALLERGENS), ([], a.NO_LISTED_ALLERGENS), (["unknown_tag"], a.UNVERIFIED), ("peanut", a.UNVERIFIED),
    (["Peanut"], a.UNVERIFIED),
])
def test_dish_status(tags, status):
    assert a.dish_allergen_status(tags)[1] == status
