"""The LP's EV input and the EV charge plan view read one EV series.

One real LP solve with an EV built by ``ev_spec_from_state`` (the LP input).
The EV energy of the energy expectation (component ``ev``) must equal the
charge plan view's planned total, and both must equal the energy the spec
asked for. Changing either path alone (a second EV estimate in the LP, or a
different series in ``_ev_plan_view``) makes these sums differ.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.energy.expectation import (
    build_expectation,
)
from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan
from custom_components.alpha_ems_manager.ems.planner.ev_inputs import (
    EvState,
    ev_spec_from_state,
)

N = 96
DT = 0.25
T0 = datetime(2027, 1, 5, 8, 0, tzinfo=UTC)
OPTS = {
    # Charge stop bound off: these tests pin the plan without it.
    "ev_charge_stop_time": "",
    "ev_planning_enabled": True,
    "ev_departure_time": "17:00:00",
    "ev_required_energy_kwh": 10.0,
    "ev_power_min_w": 1400.0,
    "ev_power_max_w": 7000.0,
}


def _solve(spec):
    price = [0.40 if i % 8 < 4 else 0.10 for i in range(N)]
    return solve_plan(
        Problem(
            steps=N,
            step_h=DT,
            import_price=price,
            export_price=[0.0] * N,
            load_kwh=[0.2] * N,
            pv_kwh=[0.0] * N,
            battery=BatterySpec(
                capacity_kwh=10.0,
            ),
            inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
            soc0_kwh=3.0,
            loads=[spec],
        )
    )


def test_lp_ev_component_equals_charge_plan_view(monkeypatch):
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("UTC")
    spec = ev_spec_from_state(OPTS, EvState(True), T0.astimezone(tz)).spec
    assert spec is not None
    plan = _solve(spec)

    expectation = build_expectation(plan, [0.2] * N, 0.0, T0, tz, plan_start=T0)
    lp_ev = sum(
        d.components_kwh["ev"]
        for d in (expectation.today, expectation.tomorrow, *expectation.horizon)
        if d is not None
    )

    monkeypatch.setattr(ems_runner, "ev_options", lambda c: {})
    runner = ems_runner.ShadowRunner()
    runner._ev_spec = spec
    runner.ev_plan = runner._ev_device_plan(T0, SimpleNamespace(plan=plan))
    view = runner._ev_plan_view(SimpleNamespace(), T0)

    assert lp_ev > 0
    assert view.total_kwh == pytest.approx(lp_ev, abs=1e-3)
    assert view.total_kwh == pytest.approx(OPTS["ev_required_energy_kwh"], abs=1e-3)


def test_plan_view_reads_the_lp_series_not_an_estimate(monkeypatch):
    """Altering the LP's EV series alone changes the view: no second estimate."""
    spec = ev_spec_from_state(OPTS, EvState(True), T0).spec
    plan = _solve(spec)
    monkeypatch.setattr(ems_runner, "ev_options", lambda c: {})
    runner = ems_runner.ShadowRunner()
    runner._ev_spec = spec
    scaled = SimpleNamespace(
        loads={k: tuple(2 * v for v in s) for k, s in plan.loads.items()}
    )
    runner.ev_plan = runner._ev_device_plan(T0, SimpleNamespace(plan=scaled))
    view = runner._ev_plan_view(SimpleNamespace(), T0)
    assert view.total_kwh == pytest.approx(2 * OPTS["ev_required_energy_kwh"], abs=1e-3)
