"""Mode: off by default (option weather_load_add_back_flex) (#5000).

With the default (option absent or off) the weather load series and the solved
night plan are exactly what they were before the option existed; with it on the
measured but unmodelled airco / deferrable energy is in the series once.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    CONF_WEATHER_LOAD_ADD_BACK_FLEX,
    DEFAULT_WEATHER_LOAD_ADD_BACK_FLEX,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from tests.test_ems_shadow_runner import NOW, _view
from tests.test_investment_plan_unchanged import _night_problem, _wear
from tests.test_joint_plan_load_once import (
    DAY,
    HOUSE,
    ROLE,
    _coord,
    _modelled_airco_coord,
)

ON = {CONF_WEATHER_LOAD_ADD_BACK_FLEX: True}
OFF = {CONF_WEATHER_LOAD_ADD_BACK_FLEX: False}
# The series is 0.05 kWh a quarter (house minus role) before the option existed.
PRE_CHANGE_QUARTER = HOUSE - ROLE


def _series(role: str, extra: dict | None = None):
    coord = _coord(role, extra=extra)
    series = ems_runner._weather_load(coord, NOW, _view(), None)
    assert series is not None
    return coord, series


def _night_plan(series):
    """The six-step night plan with the weather series as the hourly load.

    Scaled by 5 so the pre-change series gives the unmodified fixture load of
    1 kWh per hour.
    """
    problem = _night_problem(_wear({}).eur_per_dc_kwh)
    load = [5.0 * sum(series.p50[4 * i : 4 * i + 4]) for i in range(problem.steps)]
    return build_and_solve(replace(problem, load_kwh=load)), load


def test_option_defaults_to_off() -> None:
    assert DEFAULT_WEATHER_LOAD_ADD_BACK_FLEX is False


@pytest.mark.parametrize("role", ["airco", "deferrable"])
@pytest.mark.parametrize("extra", [None, OFF])
def test_default_series_and_night_plan_are_unchanged(role, extra) -> None:
    _, series = _series(role, extra)
    assert list(series.p50[:DAY]) == pytest.approx([PRE_CHANGE_QUARTER] * DAY)
    baseline = build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh))
    plan, load = _night_plan(series)
    assert load == pytest.approx([1.0] * 6)
    assert float(baseline.charge_ac_kwh.sum()) > 0.0  # the fixture really charges
    assert np.array_equal(plan.charge_ac_kwh, baseline.charge_ac_kwh)
    assert np.array_equal(plan.discharge_ac_kwh, baseline.discharge_ac_kwh)
    assert np.array_equal(plan.soc_kwh, baseline.soc_kwh)
    assert plan.emergency_floor_kwh == baseline.emergency_floor_kwh
    assert plan.physical_floor_kwh == baseline.physical_floor_kwh


@pytest.mark.parametrize("role", ["airco", "deferrable"])
def test_option_on_adds_the_unmodelled_role_once(role) -> None:
    _, series = _series(role, ON)
    assert list(series.p50[:DAY]) == pytest.approx([HOUSE] * DAY)
    assert sum(series.p50[:DAY]) == pytest.approx(HOUSE * DAY)
    off_plan, _ = _night_plan(_series(role)[1])
    on_plan, load = _night_plan(series)
    assert load == pytest.approx([2.0] * 6)
    assert not np.array_equal(on_plan.discharge_ac_kwh, off_plan.discharge_ac_kwh)


def test_option_on_never_adds_a_modelled_role() -> None:
    coord = _modelled_airco_coord()
    options = {**ems_runner.entry_options(coord), **ON}
    assert "airco" in ems_runner._modelled_roles(coord, options)
    assert ems_runner._weather_load(coord, NOW, _view(), None) is None
    zero_ext = ems_runner._weather_add_back  # direct: a modelled role adds nothing
    series = replace(
        ems_runner.snapshot_from_refresh(coord, NOW, _view()).load_forecast,
        p10=(0.0,) * 8,
        p50=(0.0,) * 8,
        p90=(0.0,) * 8,
    )
    out, _ = zero_ext(
        coord, options, series, [(0.0, 0.0, 0.0)] * 8, frozenset({"airco"}), _view()
    )
    assert list(out.p50) == [0.0] * 8


def test_shadow_difference_is_recorded_with_the_option_off_and_on() -> None:
    for extra in (None, ON):
        coord, _ = _series("airco", extra)
        shadow = coord._ems_weather_addback_shadow
        assert sum(shadow.values()) > 0.0
        assert max(shadow.values()) == pytest.approx(ROLE * DAY)


@pytest.mark.parametrize("role", ["airco", "deferrable"])
def test_by_role_shadow_filled_while_series_and_night_plan_stay_unchanged(
    role,
) -> None:
    """Mode: shadow. The per-role shadow is filled; the executed plan is not."""
    coord, series = _series(role)
    by_role = coord._ems_weather_addback_shadow_by_role
    assert max(by_role[role].values()) == pytest.approx(ROLE * DAY)
    assert sum(by_role["airco" if role == "deferrable" else "deferrable"].values()) == 0
    assert list(series.p50[:DAY]) == pytest.approx([PRE_CHANGE_QUARTER] * DAY)
    baseline = build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh))
    plan, load = _night_plan(series)
    assert load == pytest.approx([1.0] * 6)
    assert np.array_equal(plan.charge_ac_kwh, baseline.charge_ac_kwh)
    assert np.array_equal(plan.discharge_ac_kwh, baseline.discharge_ac_kwh)
    assert np.array_equal(plan.soc_kwh, baseline.soc_kwh)
    assert plan.emergency_floor_kwh == baseline.emergency_floor_kwh
    assert plan.physical_floor_kwh == baseline.physical_floor_kwh
