"""EV live path: departure 07:00, 80 % target and the 02:30 stop, per quarter."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.execution.ev import ev_intent
from custom_components.alpha_ems_manager.ems.optimizer import Problem, build_and_solve
from custom_components.alpha_ems_manager.ems.planner.ev_inputs import (
    EvState,
    ev_spec_from_state,
)

TZ = ZoneInfo("Europe/Amsterdam")
STEP = timedelta(minutes=15)
EVENING = datetime(2027, 1, 5, 22, 0, tzinfo=TZ)
OPTS = {
    "ev_planning_enabled": True,
    "ev_charge_stop_enabled": True,
    "ev_departure_time": "07:00:00",
    "ev_soc_entity": "sensor.ev_soc",
    "ev_battery_kwh": 60.0,
    "ev_power_min_w": 1400.0,
    "ev_power_max_w": 7000.0,
}


def _plan(options, soc_pct, now=EVENING):
    inputs = ev_spec_from_state(options, EvState(True, soc=soc_pct), now)
    spec = inputs.spec
    assert spec is not None
    n = spec.steps
    # Cheapest prices late in the night, so only the stop can keep the plan early.
    prices = [0.30 - 0.0005 * i for i in range(n)]
    problem = Problem(
        steps=n,
        step_h=0.25,
        import_price=prices,
        export_price=[0.0] * n,
        load_kwh=[0.0] * n,
        pv_kwh=[0.0] * n,
        battery=BatterySpec(capacity_kwh=0.001),
        inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        soc0_kwh=0.0001,
        loads=[spec],
    )
    raw = build_and_solve(problem)
    assert raw.status == "Optimal"
    kw = np.asarray(raw.load_kw[spec.name], dtype=float)
    return inputs, kw


def _intents(kw, now):
    out, prev = [], None
    for i, plan in enumerate(kw):
        t = now.astimezone(UTC) + i * timedelta(hours=1)  # dwell never blocks
        prev = ev_intent(float(plan), prev, now=t, min_kw=1.4, max_kw=7.0)
        out.append(prev.on)
    return out


def _local(now, i):
    return (now.astimezone(UTC) + i * STEP).astimezone(TZ)


def test_no_intent_after_the_stop_and_target_reached_by_departure():
    inputs, kw = _plan(OPTS, 50.0)
    spec = inputs.spec
    # 50 % -> 80 % of 60 kWh = 18 kWh battery side; 18 quarters fit before 02:30.
    delivered = float(kw.sum() * 0.25 * spec.efficiency)
    assert delivered >= spec.target_kwh - 1e-6
    for i, plan in enumerate(kw):
        local = _local(EVENING, i)
        if (local.hour, local.minute) >= (2, 30) and local.hour < 22:
            assert plan <= 1e-6, local
    assert not any(_intents(kw, EVENING)[18:])
    assert any(_intents(kw, EVENING)[:18])


def test_intent_is_off_after_the_target_is_reached():
    inputs, kw = _plan(OPTS, 70.0)
    on = np.flatnonzero(kw > 1e-6)
    assert on.size and on.max() < 18
    # Energy of the last on quarter completes the target; nothing follows.
    assert float(kw.sum() * 0.25 * inputs.spec.efficiency) == pytest.approx(
        inputs.spec.target_kwh, abs=1e-3
    )
    assert not any(_intents(kw, EVENING)[int(on.max()) + 1 :])


def test_already_at_target_never_turns_on():
    inputs, kw = _plan(OPTS, 80.0)
    assert float(kw.sum()) <= 1e-6
    assert not any(_intents(kw, EVENING))


def test_daytime_departure_before_the_stop_shortens_the_horizon():
    opts = {**OPTS, "ev_departure_time": "23:30:00"}
    inputs, kw = _plan(opts, 50.0)
    assert inputs.spec.departure_step == 6  # 22:00 -> 23:30
    assert np.all(kw[6:] <= 1e-6)
    assert float(kw.sum() * 0.25 * inputs.spec.efficiency) >= (
        inputs.spec.target_kwh - 1e-6
    )
