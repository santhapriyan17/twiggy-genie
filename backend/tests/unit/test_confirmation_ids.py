import re

import pytest

from app.domain.errors import DomainError
from app.orders import confirmations as c


def test_preview_id_format_and_uniqueness():
    ids = {c.new_preview_id() for _ in range(200)}
    assert len(ids) == 200
    assert all(re.fullmatch(c.CONFIRMATION_PATTERN, i) for i in ids)


def test_reconfirmation_id_is_deterministic_and_keyed():
    a = c.reconfirmation_id("v1", b"p" * 32, b"s" * 32)
    assert a == c.reconfirmation_id("v1", b"p" * 32, b"s" * 32)
    assert a != c.reconfirmation_id("v2", b"p" * 32, b"s" * 32)
    assert a != c.reconfirmation_id("v1", b"p" * 32, b"t" * 32)
    assert a.startswith("rc_v1_") and re.fullmatch(c.CONFIRMATION_PATTERN, a)


@pytest.mark.parametrize("bad", ["", "cf_short", "rc_v1_" + "!" * 43, "x" * 46, "cf_" + "a" * 44])
def test_bad_ids_rejected(bad):
    with pytest.raises(DomainError) as e:
        c.id_hash(bad)
    assert e.value.code == "CONFIRMATION_INVALID"


def test_snapshot_hash_canonical():
    assert c.snapshot_hash({"a": 1, "b": [1, 2]}) == c.snapshot_hash({"b": [1, 2], "a": 1})
    assert c.snapshot_hash({"a": 1}) != c.snapshot_hash({"a": 2})
