"""Seeding the price history from the stored past days (synthetic prices)."""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from unittest.mock import patch

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.ems.forecast.price import PROFILE_DAYS
from custom_components.alpha_ems_manager.ems.prices.quarters import (
    MARKET_TZ,
    market_day_quarters,
)
from custom_components.alpha_ems_manager.ems.prices.types import build_price_day
from custom_components.alpha_ems_manager.ems_runtime.prices import HISTORY_RETENTION

from .test_own_price_wiring import _coordinator, _FakeService, _FakeStore

TODAY = date(2026, 6, 20)
NOW = datetime(2026, 6, 20, 9, 0, tzinfo=MARKET_TZ)


def _shape(i: int) -> float:
    h = i / 4
    return (
        0.12
        + 0.08 * math.exp(-((h - 8) ** 2) / 4)
        + 0.10 * math.exp(-((h - 19) ** 2) / 4)
    )


def _day(day: date, complete: bool = True):
    qs = market_day_quarters(day)
    use = qs if complete else qs[:10]
    return build_price_day(
        day, "nordpool", {q: _shape(i) for i, q in enumerate(use)}, []
    )


def _seed(days):
    store = _FakeStore(*days)
    c = _coordinator(store, _FakeService(store))
    with (
        patch.object(coord_mod.dt_util, "now", return_value=NOW),
        patch.object(
            coord_mod.dt_util, "get_default_time_zone", return_value=MARKET_TZ
        ),
    ):
        c._seed_own_prices()
    return c


def _days(n):
    return [_day(TODAY - timedelta(days=k)) for k in range(n, -2, -1)]


def test_retention_derived_from_profile_days() -> None:
    assert timedelta(days=PROFILE_DAYS + 1) == HISTORY_RETENTION


def test_past_days_seeded() -> None:
    c = _seed(_days(10))
    for k in range(1, 11):
        for q in market_day_quarters(TODAY - timedelta(days=k)):
            assert q in c.price_history
    assert len(c.price_history) == 12 * 96


def test_values_are_market_prices() -> None:
    c = _seed(_days(10))
    qs = market_day_quarters(TODAY - timedelta(days=3))
    assert [c.price_history[q] for q in qs[:5]] == [_shape(i) for i in range(5)]


def test_empty_store_only_today_tomorrow() -> None:
    c = _seed([_day(TODAY), _day(TODAY + timedelta(days=1))])
    assert len(c.price_history) == 2 * 96
    assert _seed([]).price_history == {}


def test_incomplete_and_missing_days_skipped() -> None:
    days = [_day(TODAY), _day(TODAY + timedelta(days=1))]
    days.append(_day(TODAY - timedelta(days=2), complete=False))
    days.append(_day(TODAY - timedelta(days=4)))
    c = _seed(days)
    assert len(c.price_history) == 3 * 96
    assert not any(
        q in c.price_history for q in market_day_quarters(TODAY - timedelta(days=2))
    )


def test_history_bounded_and_oldest_profile_day_complete() -> None:
    n = PROFILE_DAYS + 10
    c = _seed(_days(n))
    cutoff = NOW - HISTORY_RETENTION
    assert min(c.price_history) >= cutoff
    oldest_profile = TODAY - timedelta(days=PROFILE_DAYS)
    for q in market_day_quarters(oldest_profile):
        assert q in c.price_history


def _day2(history):
    from custom_components.alpha_ems_manager.ems.forecast.price import PriceForecaster

    day2 = TODAY + timedelta(days=2)
    start = market_day_quarters(day2)[0]
    out = PriceForecaster().extend(history, start + timedelta(days=1), NOW, MARKET_TZ)
    idx = [
        k
        for k in range(len(out.series.p50))
        if out.series.start + timedelta(minutes=15 * k) >= start
    ]
    return out, {round(out.series.p50[k], 6) for k in idx}


def test_seeded_history_gives_day2_weekday_profile() -> None:
    out, values = _day2(_seed(_days(10)).price_history)
    assert out.quality == "ok"
    assert len(values) > 1


def test_empty_store_keeps_flat_day2() -> None:
    c = _seed([_day(TODAY), _day(TODAY + timedelta(days=1))])
    out, values = _day2(c.price_history)
    assert out.quality == "low"
    assert len(values) == 1
