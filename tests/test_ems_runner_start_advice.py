"""The runner sets ``insight.start_advice`` from the stored deferrable series."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.storage import DayRecord

from .test_ems_runner_insight import _cycle, _live_coordinator

RUN = [0.2, 0.4, 0.2]


def _days(n_runs: int = 3) -> dict[date, DayRecord]:
    series: list[float | None] = []
    for _ in range(n_runs):
        series += [*RUN, 0.0, 0.0, 0.0]
    series += [0.0] * (96 - len(series))
    base = date(2027, 1, 1)
    return {
        base: DayRecord(
            day=base,
            tz_key="Europe/Amsterdam",
            role_kwh={"deferrable": series},
        )
    }


def test_series_gives_non_none_start_advice():
    coord = _live_coordinator("ems_lp")
    coord.store = SimpleNamespace(days=_days())
    _cycle(coord)
    advice = coord.insight.start_advice
    assert advice is not None
    assert advice.end_step - advice.start_step == 3
    assert coord.insight.start_advice_at is not None
    assert advice.saving_eur is None or advice.saving_eur >= 0.0


def test_no_series_leaves_advice_none():
    coord = _live_coordinator("ems_lp")
    coord.store = SimpleNamespace(days={})
    _cycle(coord)
    assert coord.insight.start_advice is None
    assert coord.insight.start_advice_at is None


def test_missing_store_leaves_advice_none():
    coord = _live_coordinator("ems_lp")
    _cycle(coord)
    assert coord.insight.start_advice is None


def test_too_few_runs_leaves_advice_none():
    coord = _live_coordinator("ems_lp")
    coord.store = SimpleNamespace(days=_days(2))
    _cycle(coord)
    assert coord.insight.start_advice is None


def test_now_is_zero_so_saving_is_cost_now_minus_best():
    coord = SimpleNamespace(store=SimpleNamespace(days=_days()))
    prices = [0.40, 0.40, 0.40, 0.40, 0.10, 0.10, 0.10, 0.40]
    advice = ems_runner._start_advice(coord, prices)
    assert advice is not None
    assert advice.start_step == 4
    cost_now = 0.2 * 0.4 + 0.4 * 0.4 + 0.2 * 0.4
    assert advice.saving_eur == pytest.approx(cost_now - advice.cost_eur)
    assert advice.saving_eur > 0


def test_missing_day_breaks_the_series():
    days = _days()
    far = date(2027, 1, 5)
    days[far] = days[date(2027, 1, 1)]  # same record, later date
    series = ems_runner._deferrable_days(
        SimpleNamespace(store=SimpleNamespace(days=days)), "deferrable"
    )
    assert None in series
