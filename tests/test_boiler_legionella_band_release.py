"""Boiler planner: the upper band is released while a legionella run is open.

Mode: shadow. Synthetic values only.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import numpy as np
import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager import ems_runner as r
from custom_components.alpha_ems_manager.const import (
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_POWER_MAX_KW,
    CONF_BOILER_T_MAX_C,
    CONF_BOILER_T_MIN_C,
    CONF_BOILER_TEMPERATURE_ENTITY,
    CONF_BOILER_VOLUME_L,
)
from custom_components.alpha_ems_manager.ems.assets.boiler_buffer import (
    BoilerBufferLoad,
)
from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
    LegionellaTracker,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan
from tests.test_ems_bridge_boiler import _boiler, _snap

NOW = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
OPTIONS = {
    CONF_BOILER_PLANNING_ENABLED: True,
    CONF_BOILER_TEMPERATURE_ENTITY: "sensor.tank",
    CONF_BOILER_POWER_MAX_KW: 2.0,
    CONF_BOILER_VOLUME_L: 200,
    CONF_BOILER_T_MIN_C: 40,
    CONF_BOILER_T_MAX_C: 60,
}


def _load(start: float, release: int) -> BoilerBufferLoad:
    return BoilerBufferLoad(
        steps=16,
        step_hours=0.25,
        power_max_kw=2.0,
        volume_l=200.0,
        t_min_c=45.0,
        t_max_c=65.0,
        start_temp_c=start,
        loss_per_step=0.002,
        t_amb_c=(18.0,) * 16,
        draw_kwh_th=(0.0,) * 16,
        band_release_steps=release,
    )


def _upper(load: BoilerBufferLoad, t: int) -> float:
    """Upper bound of ``T[t] - s[t]`` (the max-band row of step t)."""
    n = load.steps
    rows = [
        r_
        for r_ in load.rows(n, 0)
        if r_.coeffs == (1.0, -1.0)
        and len(r_.columns) == 2
        and r_.columns[0] == load._temp(n, t)
    ]
    assert len(rows) == 1
    return rows[0].upper


def test_band_rows_lift_only_inside_the_release_window() -> None:
    load = _load(start=68.0, release=4)
    assert [_upper(load, t) for t in range(0, 7)] == [68.0] * 5 + [65.0] * 2


def test_band_rows_unchanged_without_a_release() -> None:
    for start in (55.0, 68.0):
        load = _load(start=start, release=0)
        assert all(_upper(load, t) == 65.0 for t in range(17))


def test_release_never_lowers_the_band_for_a_cool_tank() -> None:
    load = _load(start=50.0, release=4)
    assert all(_upper(load, t) == 65.0 for t in range(17))


def test_no_above_band_cost_inside_the_release_window() -> None:
    on = _load(start=68.0, release=4)
    off = _load(start=68.0, release=0)
    assert [on._above_active(t) for t in range(6)] == [False] * 4 + [True] * 2
    assert all(off._above_active(t) for t in range(6))


@pytest.mark.parametrize("bad", [-1, 17, True, 1.5])
def test_invalid_release_steps_refused(bad) -> None:
    with pytest.raises(ValueError, match="band_release_steps"):
        _load(start=55.0, release=bad)


def _plan_penalty(start: float, release: int) -> float:
    inp = _boiler(start_temp_c=start, band_release_steps=release)
    problem = b.build_problem_inputs(_snap(boiler=inp)).inputs.problem
    (load,) = problem.loads
    assert load.band_release_steps == release
    return solve_plan(problem).breakdown.penalty_eur


def test_lp_open_run_no_penalty_for_a_tank_above_max() -> None:
    assert _plan_penalty(68.0, 0) > 0.0
    assert _plan_penalty(68.0, 192) == pytest.approx(0.0, abs=1e-9)


def test_lp_band_applies_again_after_the_release_window() -> None:
    # Released for 1 step only: the tank is still above max afterwards.
    assert _plan_penalty(68.0, 1) < _plan_penalty(68.0, 0)
    assert _plan_penalty(68.0, 0) > 0.0


def test_lp_run_closed_and_normal_tank_plans_equal() -> None:
    inp_off = _boiler()
    inp_on = _boiler(band_release_steps=8)
    a = b.build_problem_inputs(_snap(boiler=inp_off)).inputs.problem
    c = b.build_problem_inputs(_snap(boiler=inp_on)).inputs.problem
    ka = solve_plan(a).loads["boiler_buffer"]
    kc = solve_plan(c).loads["boiler_buffer"]
    assert list(ka) == pytest.approx(list(kc))


def _runner_coord(tracker):
    def get(eid):
        return (
            SimpleNamespace(state="50.0", attributes={})
            if eid == "sensor.tank"
            else None
        )

    return SimpleNamespace(
        hass=SimpleNamespace(states=SimpleNamespace(get=get)),
        legionella_tracker=tracker,
        ems_learned=SimpleNamespace(extra={}),
    )


class _Tracker(LegionellaTracker):
    open_flag = False

    @property
    def run_open(self) -> bool:
        return self.open_flag


@pytest.mark.parametrize(
    ("run_open", "expected"), [(True, r.BOILER_LEGIONELLA_RELEASE_STEPS), (False, 0)]
)
def test_runner_passes_run_open_to_the_buffer_input(run_open, expected) -> None:
    tracker = _Tracker()
    tracker.open_flag = run_open
    inp = r.boiler_from_options(_runner_coord(tracker), OPTIONS, 96, now=NOW)
    assert inp is not None
    assert inp.band_release_steps == expected
    load = b._boiler_load(inp, 96)
    assert load.band_release_steps == expected


def test_runner_release_is_capped_by_a_short_horizon() -> None:
    tracker = _Tracker()
    tracker.open_flag = True
    inp = r.boiler_from_options(_runner_coord(tracker), OPTIONS, 4, now=NOW)
    assert inp.band_release_steps == 4


def test_battery_rows_and_reserve_identical_with_and_without_a_release() -> None:
    """A normal-temperature tank: the release changes no battery row or reserve."""
    a = build_and_solve(b.build_problem_inputs(_snap(boiler=_boiler())).inputs.problem)
    c = build_and_solve(
        b.build_problem_inputs(
            _snap(boiler=_boiler(band_release_steps=8))
        ).inputs.problem
    )
    assert np.array_equal(a.charge_ac_kwh, c.charge_ac_kwh)
    assert np.array_equal(a.discharge_ac_kwh, c.discharge_ac_kwh)
    assert np.array_equal(a.soc_kwh, c.soc_kwh)
    assert a.emergency_floor_kwh == c.emergency_floor_kwh
