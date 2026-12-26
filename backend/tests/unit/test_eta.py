import math

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.catalogue import eta


def test_haversine_known_distance():
    # Bengaluru MG Road to Indiranagar is roughly 3-5 km
    km = eta.haversine_km(12.9756, 77.6050, 12.9784, 77.6408)
    assert 3.5 < km < 4.5
    assert eta.haversine_km(12.0, 77.0, 12.0, 77.0) == 0


def test_travel_minutes_rounds_up_at_25kmph():
    assert eta.travel_minutes(0) == 0
    assert eta.travel_minutes(1, 25) == 3      # 2.4 min -> 3
    assert eta.travel_minutes(25, 25) == 60


def test_cart_eta_is_max_prep_plus_travel():
    assert eta.cart_eta([10, 25, 15], 5.0) == 25 + eta.travel_minutes(5.0)


@pytest.mark.parametrize("lat,lng", [(91, 0), (0, 181), (math.nan, 0), (0, math.inf)])
def test_invalid_coordinates(lat, lng):
    with pytest.raises(ValueError):
        eta.validate_coordinates(lat, lng)


@given(st.floats(0, 100), st.floats(0, 100))
def test_travel_monotonic(a, b):
    lo, hi = sorted((a, b))
    assert eta.travel_minutes(lo) <= eta.travel_minutes(hi)
