"""The simulator schedule keeps a real-time cancel window and the strict stage order the DB CHECK demands."""

from datetime import UTC, datetime, timedelta

import pytest

from app.config.settings import Settings
from app.orders import lifecycle

NOW = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)


def _schedule(monkeypatch: pytest.MonkeyPatch, scale: float, window: int, prep: int = 20, eta: int = 40):
    settings = Settings(sim_time_scale=scale, cancel_window_seconds=window)
    monkeypatch.setattr(lifecycle, "get_settings", lambda: settings)
    return lifecycle.schedule_from(NOW, prep, eta)


def _strictly_ordered(s: dict[str, datetime]) -> bool:
    keys = ["placed_at", "accepted_at", "preparing_at", "out_for_delivery_at", "delivered_at"]
    return all(s[a] < s[b] for a, b in zip(keys, keys[1:], strict=False))


@pytest.mark.parametrize("scale", [0.01, 0.1, 1.0])
def test_cancel_window_holds_at_any_time_scale(monkeypatch: pytest.MonkeyPatch, scale: float) -> None:
    s = _schedule(monkeypatch, scale, window=120)
    assert s["preparing_at"] - NOW >= timedelta(seconds=120)
    assert _strictly_ordered(s)


def test_accepted_stays_fast_and_later_gaps_are_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    s = _schedule(monkeypatch, 0.1, window=120)
    assert s["accepted_at"] - NOW == timedelta(seconds=3)
    # prep 20 min, ETA 40 min at scale 0.1: out 120 s, delivered 240 s, both shifted by 120 - 6 = 114 s
    assert s["out_for_delivery_at"] - NOW == timedelta(seconds=234)
    assert s["delivered_at"] - NOW == timedelta(seconds=354)


def test_slow_scale_needs_no_shift(monkeypatch: pytest.MonkeyPatch) -> None:
    s = _schedule(monkeypatch, 3.0, window=120)
    assert s["preparing_at"] - NOW == timedelta(seconds=180)
    assert s["out_for_delivery_at"] - NOW == timedelta(seconds=60 * 20 * 3)
