"""Winter reserve on a cold-started coordinator (issue #2643, G-1).

A fresh :class:`EmergencyReserveRuntime` stands for the restart: no held level,
no last-good floors, no completed attempt. Synthetic values only (normal target
30 %, winter target 40 %, planned-interruption target 100 %). The inverter's own
discharge cutoff is a read-back value here and is never written.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager.const import CONF_EMERGENCY_RESERVE_ENABLED
from custom_components.alpha_ems_manager.ems.emergency_reserve import runtime as rt
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import RiskLevel

from .ems.test_emergency_reserve_runtime import (
    _WINTER_OPTIONS,
    DEC_15,
    NOW,
    _coord,
    _fc,
    _inputs,
    _planned,
    _Source,
    _use,
    _weather,
)

STATES = ["off", "on_not_raised", "on_raised"]
NORMAL_FRAC, WINTER_FRAC = 0.3, 0.4
#: A synthetic read-back of the inverter's own cutoff; read, never written.
READBACK_CUTOFF = 10

#: Mild forecast on a date inside the winter window, and a cold forecast on a
#: date outside it (the season then comes from the temperature).
SCENARIOS = {
    "mild_in_window": (DEC_15, 9.0),
    "cold_outside_window": (NOW, 2.0),
}


def _options(state: str) -> dict:
    return {**_WINTER_OPTIONS, CONF_EMERGENCY_RESERVE_ENABLED: state != "off"}


async def _cold_start(monkeypatch, state, now, temp, *, fail=False):
    """The first ``async_prepare`` of a fresh runtime; returns what it left."""
    options = _options(state)
    _use(monkeypatch, *((_Source(_planned(now)),) if state == "on_raised" else ()))
    if fail:

        async def boom(*_args):
            raise RuntimeError("source gone")

        monkeypatch.setattr(rt.EmergencyReserveRuntime, "_prepare", boom)
    coord = _coord(options)
    coord.weather = _weather(temp, start=now)
    runtime = rt.EmergencyReserveRuntime()
    assert runtime.reserve_attempted is False
    out = await runtime.async_prepare(
        coord, options, now, _inputs(load_forecast=_fc(3.0))
    )
    assert runtime.reserve_attempted is True
    return coord, runtime, out, options


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
@pytest.mark.parametrize("state", STATES)
async def test_first_problem_after_restart_carries_the_winter_step_floors(
    monkeypatch, state, scenario
):
    """AC-1."""
    now, temp = SCENARIOS[scenario]
    coord, runtime, out, _ = await _cold_start(monkeypatch, state, now, temp)
    floors = out.problem.emergency_floor_frac
    if state == "off":
        assert floors is None
        assert coord.emergency_reserve is None
        return
    assert runtime.reserve_source == "fresh"
    assert coord.emergency_reserve.risk.season_level is RiskLevel.WINTER
    assert floors is not None and len(floors) == out.problem.steps
    assert floors == coord.emergency_reserve.floor_frac_per_step
    assert all(f > 0.0 for f in floors)
    if state == "on_not_raised":
        assert floors == (pytest.approx(WINTER_FRAC),) * len(floors)
        return
    # Raised: the higher floor wins on the interruption steps, the winter
    # floor holds everywhere else.
    assert min(floors) == pytest.approx(WINTER_FRAC)
    assert max(floors) > WINTER_FRAC


@pytest.mark.parametrize("state", STATES)
async def test_failed_reserve_attempt_falls_back_to_the_normal_floors_never_zero(
    monkeypatch, state
):
    """AC-2."""
    now, temp = SCENARIOS["mild_in_window"]
    _prepared, runtime, out, options = await _cold_start(
        monkeypatch, state, now, temp, fail=True
    )
    floors = out.problem.emergency_floor_frac
    if state == "off":
        # Feature off: no floor is imposed, and none is invented as 0.
        assert floors is None
        assert runtime.reserve_source is None
        return
    assert runtime.reserve_source == "fallback"
    normal = rt.targets_from_options(options).normal
    assert normal == pytest.approx(NORMAL_FRAC)
    assert floors == (pytest.approx(NORMAL_FRAC),) * out.problem.steps
    assert all(f > 0.0 for f in floors)


@pytest.mark.parametrize("state", STATES)
async def test_idle_floor_hold_writes_the_winter_write_floor_after_restart(
    monkeypatch, setup_integration, state
):
    """AC-3: the hold the idle coordinator writes follows the winter floor."""
    from custom_components.alpha_ems_manager.ems.reserve_model.rounding import (
        rounded_cutoff_percent,
    )
    from custom_components.alpha_ems_manager.plan import build_plan

    now, temp = SCENARIOS["mild_in_window"]
    prepared, _runtime, _out, options = await _cold_start(monkeypatch, state, now, temp)
    coord = setup_integration.runtime_data
    coord.emergency_reserve = prepared.emergency_reserve
    decision = coord.emergency_reserve
    reserve_now = (
        decision.current_reserve_frac * 100.0 if decision is not None else None
    )
    physical = rt.physical_floor_percent(0.0, options, float(READBACK_CUTOFF))
    resolved = rt.effective_discharge_floor_percent(physical, reserve_now)
    plan = build_plan(
        soc_percent=50.0,
        capacity_kwh=10.0,
        max_charge_kw=5.0,
        max_discharge_kw=5.0,
        round_trip_efficiency_percent=90.0,
        configured_min_soc_percent=resolved,
        today_forecast=None,
        tomorrow_forecast=None,
        elapsed_intervals=0,
        today=now.date(),
        discharge_floor_percent=resolved,
        reserve_binds=resolved > physical,
    )
    coord.data = {"battery_plan": plan}
    sent: list[tuple] = []

    async def send(steps, *, now, verify):
        sent.append((steps, now))
        return True

    with (
        patch.object(coord, "_discharge_cutoff_readback", lambda: READBACK_CUTOFF),
        patch.object(coord, "_async_send_locked", side_effect=send),
    ):
        wanted = coord._floor_hold_percent()
        if state == "off":
            # No reserve: the hold stays on the policy floor, never the winter one.
            assert wanted == plan.reserve.rounded_write_floor_percent
            assert READBACK_CUTOFF <= wanted < WINTER_FRAC * 100.0
            return
        write_floor = plan.reserve.write_floor_percent
        assert write_floor == pytest.approx(
            max(physical, decision.current_reserve_frac * 100.0)
        )
        assert write_floor >= READBACK_CUTOFF
        assert wanted == plan.reserve.rounded_write_floor_percent
        assert wanted == rounded_cutoff_percent(write_floor)
        if state == "on_not_raised":
            assert write_floor == pytest.approx(WINTER_FRAC * 100.0)
        else:
            assert write_floor >= WINTER_FRAC * 100.0
        assert wanted >= READBACK_CUTOFF
        landed = await coord._async_write_floor_hold(
            (SimpleNamespace(),), wanted, now=now, verify=None
        )
    assert landed is True
    assert len(sent) == 1
    assert coord._floor_hold[0] == wanted
