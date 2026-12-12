"""Tests for pure price-source selection."""

from __future__ import annotations

from datetime import date

from custom_components.alpha_ems_manager.ems.prices.quarters import (
    market_day_quarters,
)
from custom_components.alpha_ems_manager.ems.prices.select import (
    select_prices,
)
from custom_components.alpha_ems_manager.ems.prices.types import (
    PriceDay,
    error_price_day,
)

DAY = date(2026, 10, 24)


def _day(source, values=None, day=DAY, complete=True):
    quarters = market_day_quarters(day)
    if values is None:
        values = [0.1] * len(quarters)
    return PriceDay(day, source, tuple(zip(quarters, values, strict=False)), complete)


def _fetch(price_day):
    return lambda _day: price_day


def _boom(_day):
    raise RuntimeError("down")


def test_primary_failure_falls_through():
    sel = select_prices(DAY, [("np", _boom), ("ec", _fetch(_day("ec")))])
    assert sel.day.source == "ec"
    assert [(a.source, a.ok) for a in sel.attempts] == [("np", False), ("ec", True)]
    assert "down" in sel.attempts[0].reason
    assert sel.plausibility.status == "unchecked"


def test_all_failing_lists_every_attempt():
    sel = select_prices(
        DAY, [("a", _boom), ("b", _fetch(error_price_day(DAY, "b", "bad")))]
    )
    assert sel.day is None
    assert [a.source for a in sel.attempts] == ["a", "b"]
    assert not any(a.ok for a in sel.attempts)
    assert sel.attempts[1].reason == "bad"


def test_empty_sources():
    sel = select_prices(DAY, [])
    assert sel.day is None and sel.attempts == ()


def test_incomplete_primary_is_skipped():
    short = _day("np", [0.1] * 95)
    sel = select_prices(DAY, [("np", _fetch(short)), ("ec", _fetch(_day("ec")))])
    assert sel.day.source == "ec"
    assert sel.attempts[0].ok is False


def test_wrong_count_with_complete_flag_is_rejected():
    short = _day("np", [0.1] * 95)
    short = PriceDay(DAY, "np", short.prices, True)
    sel = select_prices(DAY, [("np", _fetch(short))])
    assert sel.day is None
    assert "expected 96" in sel.attempts[0].reason


def test_agreeing_sources_ok():
    sel = select_prices(DAY, [("np", _fetch(_day("np"))), ("ec", _fetch(_day("ec")))])
    assert sel.day.source == "np"
    assert sel.plausibility.status == "ok"
    assert sel.plausibility.compared_with == "ec"
    assert sel.plausibility.deviating_quarters == 0


def test_deviation_flagged_and_primary_kept():
    other = [0.1] * 96
    for i in range(10):  # ~10 % of 96 quarters
        other[i] = 0.2
    sel = select_prices(
        DAY, [("np", _fetch(_day("np"))), ("ec", _fetch(_day("ec", other)))]
    )
    assert sel.day.source == "np"
    assert all(v == 0.1 for _, v in sel.day.prices)
    assert sel.plausibility.status == "deviation"
    assert sel.plausibility.deviating_quarters == 10
    assert abs(sel.plausibility.max_abs_diff - 0.1) < 1e-9


def test_small_deviating_share_is_ok():
    other = [0.1] * 96
    for i in range(4):
        other[i] = 0.2
    sel = select_prices(
        DAY, [("np", _fetch(_day("np"))), ("ec", _fetch(_day("ec", other)))]
    )
    assert sel.plausibility.status == "ok"
    assert sel.plausibility.deviating_quarters == 4


def test_diff_within_tolerance_not_counted():
    other = [0.1 + 0.004] * 96
    sel = select_prices(
        DAY, [("np", _fetch(_day("np"))), ("ec", _fetch(_day("ec", other)))]
    )
    assert sel.plausibility.status == "ok"
    assert sel.plausibility.deviating_quarters == 0


def test_out_of_range_invalidates_source():
    for bad in (5.01, -1.01, float("nan"), float("inf")):
        values = [0.1] * 96
        values[3] = bad
        sel = select_prices(
            DAY, [("np", _fetch(_day("np", values))), ("ec", _fetch(_day("ec")))]
        )
        assert sel.day.source == "ec"
        assert sel.attempts[0].ok is False


def test_invalid_second_source_gives_unchecked():
    values = [0.1] * 96
    values[0] = 9.0
    sel = select_prices(
        DAY, [("np", _fetch(_day("np"))), ("ec", _fetch(_day("ec", values)))]
    )
    assert sel.day.source == "np"
    assert sel.plausibility.status == "unchecked"
    assert [a.ok for a in sel.attempts] == [True, False]


def test_dst_days_use_92_and_100_quarters():
    for d, n in ((date(2026, 3, 29), 92), (date(2026, 10, 25), 100)):
        sel = select_prices(d, [("np", _fetch(_day("np", [0.1] * n, day=d)))])
        assert len(sel.day.prices) == n


def test_module_has_no_homeassistant_import():
    from pathlib import Path

    import custom_components.alpha_ems_manager.ems.prices.select as mod

    assert "homeassistant" not in Path(mod.__file__).read_text()
