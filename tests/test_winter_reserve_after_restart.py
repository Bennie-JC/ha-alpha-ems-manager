"""Winter reserve on a cold-started coordinator (issue #2643, G-1).

A fresh :class:`EmergencyReserveRuntime` stands for the restart: no held level,
no last-good floors, no completed attempt. Synthetic values only (normal target
30 %, winter target 40 %, planned-interruption target 100 %). The inverter's own
discharge cutoff is a read-back value here and is never written.
"""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.const import CONF_EMERGENCY_RESERVE_ENABLED
from custom_components.alpha_ems_manager.ems.emergency_reserve import runtime as rt
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import RiskLevel
from custom_components.alpha_ems_manager.ems.reserve_model import rounded_cutoff_percent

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


def _lp_frac(floor: float) -> float:
    """A reserve floor above the minimum is planned as its rounded write floor."""
    return rounded_cutoff_percent(round(floor * 100.0, 6)) / 100.0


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
        coord, options, now, _inputs(load_forecast=_fc(0.0))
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
    # The LP floor is the rounded write floor of the decided reserve (#3627).
    decided = coord.emergency_reserve.floor_frac_per_step
    assert all(
        f == pytest.approx(_lp_frac(d)) for f, d in zip(floors, decided, strict=True)
    )
    assert all(f > 0.0 for f in floors)
    if state == "on_not_raised":
        assert floors == (pytest.approx(_lp_frac(WINTER_FRAC)),) * len(floors)
        return
    # Raised: the higher floor wins on the interruption steps, the winter
    # floor holds everywhere else.
    assert min(floors) == pytest.approx(_lp_frac(WINTER_FRAC))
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
    assert floors == (pytest.approx(_lp_frac(NORMAL_FRAC)),) * out.problem.steps
    assert all(f > 0.0 for f in floors)
