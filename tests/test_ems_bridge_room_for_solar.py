"""Synthetic acceptance: the planner makes room for tomorrow's solar (#3133).

Real optimizer through the bridge, invented numbers only. The helpers are the
private ones of ``test_ems_bridge_terminal``.
"""

from __future__ import annotations

import numpy as np
import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems.reserve_model import rounded_cutoff_percent
from tests.test_ems_bridge_terminal import T0, _fc, _problem, _snap

CAP_KWH = 10.0
MIN_SOC_PCT = 10.0
# The LP plans against the rounded write floor of the minimum SoC (#3627).
RESERVE_KWH = CAP_KWH * rounded_cutoff_percent(MIN_SOC_PCT) / 100.0
LOAD_KW = 0.4
SUNNY_KW = 2.4  # >= 1.5x the load over the PV hours
CLOUDY_KW = 0.2
DAY2_PV = range(96 + 24, 96 + 72)  # 06:00-18:00 tomorrow


def _prices(n: int) -> list[float]:
    # Cheap night, normal day, dear evening; repeats per day.
    day = [0.10] * 24 + [0.25] * 40 + [0.45] * 16 + [0.25] * 16
    return [day[i % 96] for i in range(n)]


def _series(vals: list[float]) -> ForecastSeries:
    p = tuple(vals)
    return ForecastSeries(T0, T0, 15, p, p, p)


def _pv(n: int, tomorrow_kw: float) -> list[float]:
    pv = [0.0] * n
    for i in range(32, min(72, n)):  # today: a modest PV block in both variants
        pv[i] = 0.5
    for i in DAY2_PV:
        if i < n:
            pv[i] = tomorrow_kw
    return pv


def _solve(n: int, tomorrow_kw: float, soc: float = 1.5):
    snap = _snap(
        n=n,
        soc_kwh=soc,
        imp=_prices(n),
        exp=[0.05] * n,
        load_forecast=_fc(n, LOAD_KW),
        pv_forecast=_series(_pv(n, tomorrow_kw)),
    )
    problem = _problem(snap)
    return problem, build_and_solve(problem)


def _night_idx(n: int) -> list[int]:
    # 22:00-06:00 of every day.
    return [i for i in range(n) if i % 96 < 24 or i % 96 >= 88]


@pytest.fixture(scope="module")
def sunny():
    return _solve(192, SUNNY_KW)


@pytest.fixture(scope="module")
def cloudy():
    return _solve(192, CLOUDY_KW)


def _night_grid_charge(sol, n: int = 192) -> float:
    # Night before tomorrow's PV: tonight 22:00 up to tomorrow's 06:00.
    idx = [i for i in _night_idx(n) if 88 <= i < 120]
    return float(np.asarray(sol.charge_ac_kwh)[idx].sum())


def test_sunny_tomorrow_avoids_cheap_night_grid_charging(sunny, cloudy):
    s = _night_grid_charge(sunny[1])
    c = _night_grid_charge(cloudy[1])
    assert c > 1.0, c  # the cloudy variant does use the cheap night
    assert s <= 1.0, s
    assert s <= 0.15 * c, (s, c)


def test_room_at_the_start_of_the_surplus_covers_the_expected_surplus(sunny):
    _, sol = sunny
    pv = _pv(192, SUNNY_KW)
    first = DAY2_PV.start
    # Expected surplus: PV minus load over the surplus quarters, in kWh.
    surplus = sum(max(0.0, pv[i] - LOAD_KW) * 0.25 for i in DAY2_PV)
    usable = CAP_KWH - RESERVE_KWH
    soc_at_start = float(np.asarray(sol.soc_kwh)[first - 1])
    room = CAP_KWH - soc_at_start
    assert room >= min(surplus, usable) - 1e-3, (room, surplus, usable)


@pytest.mark.parametrize("variant", ["sunny", "cloudy"])
def test_soc_never_below_the_reserve(variant, sunny, cloudy):
    problem, sol = sunny if variant == "sunny" else cloudy
    reserve = np.full(192, problem.battery.capacity_kwh * problem.battery.min_soc_frac)
    if problem.emergency_floor_frac is not None:
        reserve = np.maximum(
            reserve,
            np.asarray(problem.emergency_floor_frac) * problem.battery.capacity_kwh,
        )
    assert reserve.min() == pytest.approx(RESERVE_KWH)
    assert (np.asarray(sol.soc_kwh) >= reserve - 1e-3).all()


def _assert_short_horizon_terminal_and_reserve() -> None:
    problem, sol = _solve(48, SUNNY_KW, soc=3.0)
    assert problem.terminal is not None
    assert problem.terminal_basis == "horizon_tail_filled"
    assert sol.end_soc_kwh >= RESERVE_KWH - 1e-3


def test_short_horizon_keeps_a_terminal_and_the_reserve():
    _assert_short_horizon_terminal_and_reserve()


def test_counter_proof_without_the_filled_terminal_case_d_goes_red(monkeypatch):
    # Reverting P-1566 is equivalent to terminal_for_horizon returning None.
    monkeypatch.setattr(b, "terminal_for_horizon", lambda *a, **k: None)
    with pytest.raises(AssertionError):
        _assert_short_horizon_terminal_and_reserve()
