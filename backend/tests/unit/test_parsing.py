import pytest

from app.genie.parsing import AFFIRM, AMBIGUOUS, MODIFY, NEGATIVE, classify


@pytest.mark.parametrize("text", ["yes", "Yes!", "yep", "go ahead", "place it", "confirm", "ok place the order",
                                  "sure", "yes please", "haan"])
def test_affirm(text):
    assert classify(text) == AFFIRM


@pytest.mark.parametrize("text", ["no", "nope", "cancel", "don't place the order", "stop", "not now", "wait"])
def test_negative(text):
    assert classify(text) == NEGATIVE


@pytest.mark.parametrize("text", ["yes but make it 3", "yes, remove the naan", "ok but less spicy",
                                  "yes add a lassi", "sure, swap the curry"])
def test_modify_never_affirms(text):
    assert classify(text) == MODIFY


@pytest.mark.parametrize("text", ["maybe", "hmm", "I guess?", "yes no", "what is the total?", "probably"])
def test_ambiguous(text):
    assert classify(text) == AMBIGUOUS
