"""Plausibility check of an own-engine price series (invented prices)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from custom_components.alpha_ems_manager.ems.forecast.price_plausibility import (
    REASON_EMPTY,
    REASON_GAP,
    REASON_OUT_OF_BOUNDS,
    REASON_SHORT_HORIZON,
    REASON_STALE,
    price_plausibility,
)

START = datetime(2027, 3, 10, 0, 0, tzinfo=UTC)
END = START + timedelta(days=1)
NOW = START + timedelta(hours=9)


def _day(count: int = 96, price: float = 0.12) -> list[tuple[datetime, float]]:
    return [(START + timedelta(minutes=15 * i), price) for i in range(count)]


def test_valid_series_is_plausible() -> None:
    result = price_plausibility(_day(), now=NOW, horizon=END)
    assert result.ok and result.reason is None


def test_empty_series_is_rejected() -> None:
    assert price_plausibility([], now=NOW, horizon=END).reason == REASON_EMPTY


def test_gap_is_rejected() -> None:
    rows = _day()
    del rows[40]
    assert price_plausibility(rows, now=NOW, horizon=END).reason == REASON_GAP


def test_spike_and_negative_outlier_are_rejected() -> None:
    for bad in (25.0, -9.0):
        rows = _day()
        rows[10] = (rows[10][0], bad)
        result = price_plausibility(rows, now=NOW, horizon=END)
        assert result.reason == REASON_OUT_OF_BOUNDS


def test_short_horizon_is_rejected() -> None:
    result = price_plausibility(_day(80), now=NOW, horizon=END)
    assert result.reason == REASON_SHORT_HORIZON


def test_stale_series_is_rejected() -> None:
    later = END + timedelta(hours=1)
    result = price_plausibility(_day(), now=later, horizon=later + timedelta(hours=2))
    assert result.reason == REASON_STALE
