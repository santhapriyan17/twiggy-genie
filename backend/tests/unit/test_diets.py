import itertools

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.domain import diets as d

DIET = st.sampled_from(d.DIETS)


def test_allowed_sets_are_nested():
    assert d.ALLOWED["jain"] < d.ALLOWED["veg"] < d.ALLOWED["eggetarian"] < d.ALLOWED["nonveg"]


@pytest.mark.parametrize("diet,veg_type,jain,ok", [
    ("jain", "veg", True, True), ("jain", "veg", False, False), ("jain", "egg", False, False),
    ("veg", "veg", False, True), ("veg", "egg", False, False), ("eggetarian", "egg", False, True),
    ("eggetarian", "nonveg", False, False), ("nonveg", "nonveg", False, True),
])
def test_is_allowed(diet, veg_type, jain, ok):
    assert d.is_allowed(diet, None, veg_type, jain) is ok


@given(DIET, st.one_of(st.none(), DIET), st.one_of(st.none(), DIET))
def test_tighten_never_broadens(profile, current, requested):
    new, broadened = d.tighten(profile, current, requested)
    before = d.allowed_classes(profile, current)
    after = d.allowed_classes(profile, new)
    assert after <= before
    assert after <= d.ALLOWED[profile]
    if requested is not None:
        assert after <= d.ALLOWED[requested] or broadened
        assert broadened == (not d.ALLOWED[requested] <= before)


def test_tighten_examples():
    assert d.tighten("nonveg", None, "veg") == ("veg", False)
    assert d.tighten("jain", None, "nonveg") == (None, True)       # cannot loosen, flagged
    assert d.tighten("veg", "jain", "eggetarian") == ("jain", True)
    assert d.tighten("veg", None, "veg") == (None, False)


def test_every_pair_intersection_is_a_named_diet():
    for a, b in itertools.product(d.DIETS, repeat=2):
        assert d.diet_for_classes(d.ALLOWED[a] & d.ALLOWED[b]) in d.DIETS
