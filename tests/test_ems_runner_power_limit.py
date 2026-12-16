"""The learned power limit reaches the planner's battery bounds (min only)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    CONF_EMERGENCY_RESERVE_ENABLED,
    CONF_EMERGENCY_TARGET_NORMAL,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve import runtime as rt
from custom_components.alpha_ems_manager.ems.forecast.power_learn import (
    BandEntry,
    band_key,
)
from custom_components.alpha_ems_manager.ems.insight.achievable_power import (
    AchievablePowerState,
    effective_power_limits,
)
from custom_components.alpha_ems_manager.ems.planner import committed as committed_mod

from .test_ems_shadow_comparisons import _lp_solver
from .test_ems_shadow_runner import NOW, _coordinator, _view

# SoC 5.0 of 10.0 kWh is 50 %: the 50-70 band, in both directions.
EVIDENCE = NOW.astimezone(UTC)
ON = {CONF_EMERGENCY_RESERVE_ENABLED: True, CONF_EMERGENCY_TARGET_NORMAL: 0.3}


def _state(charge=None, discharge=None, age=timedelta(0)) -> AchievablePowerState:
    state = AchievablePowerState()
    for direction, limit in (("charge", charge), ("discharge", discharge)):
        if limit is not None:
            state.bands[band_key(direction, 50.0)] = BandEntry(
                limit_kw=limit,
                confirmations=3,
                last_evidence=EVIDENCE - age,
            )
    return state


def _problem(coord):
    snap = ems_runner.snapshot_from_refresh(coord, NOW, _view())
    return snap, ems_runner.build_problem_inputs(snap).inputs.problem


def _coord(state, options=None, min_soc=10.0):
    coord = _coordinator(_lp_solver)
    coord.achievable_power = state
    coord.config.battery_min_soc_percent = min_soc
    coord.entry.options = options or {}
    return coord


def test_effective_power_limits_is_a_min_that_ignores_none():
    assert effective_power_limits(5.0, 3.0) == 3.0
    assert effective_power_limits(5.0, 8.0) == 5.0
    assert effective_power_limits(5.0, None) == 5.0
    assert effective_power_limits(None, 3.0) == 3.0
    assert effective_power_limits(None, None) is None
    assert effective_power_limits(5.0, float("nan")) == 5.0
    assert effective_power_limits(5.0, -1.0) == 5.0


def test_active_learned_limit_below_configured_is_the_bound():
    coord = _coord(_state(charge=3.0, discharge=2.5))
    snap, problem = _problem(coord)
    assert (snap.battery_max_charge_kw, snap.battery_max_discharge_kw) == (3.0, 2.5)
    assert problem.battery.max_charge_kw == 3.0
    assert problem.battery.max_discharge_kw == 2.5
    applied = coord.achievable_power.diagnostics()["applied_by"]
    assert applied["charge"]["source"] == "learned"
    assert applied["discharge"]["source"] == "learned"


def test_one_direction_only_lowers_that_direction():
    coord = _coord(_state(charge=3.0))
    _, problem = _problem(coord)
    assert problem.battery.max_charge_kw == 3.0
    assert problem.battery.max_discharge_kw == 5.0
    applied = coord.achievable_power.last_applied
    assert applied["discharge"]["source"] == "configured"


@pytest.mark.parametrize(
    "age", [timedelta(days=8), timedelta(days=15)], ids=["retest", "expired"]
)
def test_retest_and_expired_use_the_configured_limit(age):
    coord = _coord(_state(charge=3.0, discharge=2.5, age=age))
    _, problem = _problem(coord)
    assert problem.battery.max_charge_kw == 5.0
    assert problem.battery.max_discharge_kw == 5.0
    assert coord.achievable_power.last_applied["charge"]["source"] == "configured"


def test_not_computed_uses_the_configured_limit():
    coord = _coord(AchievablePowerState())
    _, problem = _problem(coord)
    assert problem.battery.max_charge_kw == 5.0
    assert problem.battery.max_discharge_kw == 5.0


def test_a_learned_limit_in_another_band_is_ignored():
    state = AchievablePowerState()
    state.bands[band_key("charge", 95.0)] = BandEntry(
        limit_kw=1.0, confirmations=3, last_evidence=EVIDENCE
    )
    _, problem = _problem(_coord(state))
    assert problem.battery.max_charge_kw == 5.0


def test_learned_above_configured_never_raises():
    coord = _coord(_state(charge=9.0, discharge=9.0))
    _, problem = _problem(coord)
    assert problem.battery.max_charge_kw == 5.0
    assert problem.battery.max_discharge_kw == 5.0
    assert coord.achievable_power.last_applied["charge"]["source"] == "configured"


def test_no_state_on_the_coordinator_keeps_configured():
    coord = _coord(None)
    _, problem = _problem(coord)
    assert problem.battery.max_charge_kw == 5.0


@pytest.mark.parametrize(
    ("options", "min_soc"),
    [({}, 10.0), (ON, 20.0), (ON, 2.0)],
    ids=["reserve_off", "on_not_raised", "on_raised"],
)
def test_floor_is_unchanged_and_the_bound_applied(options, min_soc):
    plain = _coord(AchievablePowerState(), options, min_soc)
    learned = _coord(_state(charge=3.0, discharge=2.0), options, min_soc)
    snap_plain, _ = _problem(plain)
    snap_learned, problem = _problem(learned)
    expected = rt.physical_floor_percent(min_soc, options)
    assert snap_plain.battery_min_soc_percent == expected
    assert snap_learned.battery_min_soc_percent == expected
    assert problem.battery.min_soc_frac == pytest.approx(expected / 100.0)
    assert problem.battery.max_charge_kw == 3.0
    assert problem.battery.max_discharge_kw == 2.0
    if options and min_soc == 2.0:
        assert expected == 4.0  # raised above the configured minimum


def test_committed_step_rerun_sees_the_same_bounds(monkeypatch):
    seen = {}
    real = committed_mod.committed_steps

    def spy(inputs, **kw):
        seen["i"] = inputs
        return real(inputs, **kw)

    coord = _coord(_state(charge=3.0, discharge=2.0))
    monkeypatch.setattr(ems_runner, "committed_steps", spy)
    asyncio.run(coord.ems_shadow.async_run(coord, NOW, _view()))
    assert seen["i"].max_charge_kw == 3.0
    assert seen["i"].max_discharge_kw == 2.0


def test_restored_state_applies_on_the_first_run():
    stored = _state(charge=3.0, discharge=2.0).to_dict()
    restored = AchievablePowerState.from_dict(stored)  # the restart path
    coord = _coord(restored)
    _, problem = _problem(coord)  # first snapshot after the restart
    assert problem.battery.max_charge_kw == 3.0
    assert problem.battery.max_discharge_kw == 2.0


def test_unknown_soc_keeps_configured_and_says_why():
    state = _state(charge=3.0)
    assert state.apply_limits(None, 5.0, 5.0, NOW) == (5.0, 5.0)
    assert state.last_applied["charge"]["reason"] == "soc_unknown"


def test_never_commanded_before_a_run_reports_not_computed():
    block = AchievablePowerState().diagnostics(datetime(2027, 1, 5, tzinfo=UTC))
    assert block["applied_by"]["charge"]["source"] == "not computed"
    assert block["applied_by"]["bms_limit"] == "not applicable"
