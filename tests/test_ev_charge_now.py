"""EV charge-now: LP input only, capped at the deliverable energy, gated."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import PLATFORMS
from custom_components.alpha_ems_manager.ems.ev import const as ev_c
from custom_components.alpha_ems_manager.ems.planner.ev_inputs import (
    EvState,
    ev_spec_from_state,
)
from custom_components.alpha_ems_manager.switch import AlphaEmsEvChargeNowSwitch

TZ = ZoneInfo("Europe/Amsterdam")
NOW = datetime(2027, 1, 5, 10, 7, tzinfo=TZ)
OPTS = {
    "ev_planning_enabled": True,
    "ev_departure_time": "23:00:00",
    "ev_required_energy_kwh": 10.0,
    "ev_power_min_w": 1400.0,
    "ev_power_max_w": 7000.0,
}


def test_switch_platform_registered():
    assert "switch" in PLATFORMS


def test_charge_now_requires_target_at_earliest_step():
    r = ev_spec_from_state(OPTS, EvState(True, charge_now=True), NOW)
    spec = r.spec
    assert spec is not None and r.reason is None
    # 10 kWh at 7 kW (1.75 kWh per 15-minute step) takes six steps.
    assert spec.departure_step == 6
    assert spec.required_kwh == pytest.approx(10.0)
    assert spec.soft_target_kwh is None
    assert spec.shortfall_cost_eur_per_kwh == 0.0


def test_charge_now_off_is_unchanged():
    on = ev_spec_from_state(OPTS, EvState(True, charge_now=False), NOW).spec
    base = ev_spec_from_state(OPTS, EvState(True), NOW).spec
    assert on == base
    assert base.departure_step > 6


def test_unreachable_target_is_capped_and_feasible():
    r = ev_spec_from_state(OPTS, EvState(True, charge_now=True), NOW, steps=2)
    spec = r.spec
    assert r.reason == "charge_now_partial"
    assert spec.departure_step == 2
    assert spec.required_kwh == pytest.approx(3.5)
    assert spec.infeasible_reason is None


def test_import_limit_caps_charge_now():
    opts = {**OPTS, ev_c.CONF_EV_GRID_IMPORT_LIMIT_KW: 2.0}
    r = ev_spec_from_state(opts, EvState(True, charge_now=True), NOW, steps=8)
    assert r.reason == "charge_now_partial"
    assert r.spec.infeasible_reason is None
    assert r.spec.required_kwh < 10.0


@dataclass(frozen=True)
class _P:
    steps: int = 96
    step_h: float = 0.25
    loads: tuple = ()
    max_import_kw: float | None = None
    discharge_house_only_steps: tuple | None = None


@dataclass(frozen=True)
class _Inp:
    problem: _P
    fallback_problem: object = None


def _runner(monkeypatch, *, connected=True, outage=None, options=OPTS):
    options = {**options, "ev_control_stage": "live"}  # shadow adds no LP load
    monkeypatch.setattr(ems_runner, "ev_options", lambda c: options)
    monkeypatch.setattr(
        ems_runner, "read_ev_state", lambda *a: EvState(connected, soc=None)
    )
    data = None if outage is None else {"outage": {"state": outage}}
    coordinator = SimpleNamespace(data=data, ev_charge_now=True, hass=None)
    return ems_runner.ShadowRunner(), coordinator


def test_runner_plans_charge_now(monkeypatch):
    runner, coordinator = _runner(monkeypatch, outage="normal")
    result = runner._with_ev(coordinator, NOW, _Inp(_P()))
    assert len(result.problem.loads) == 1
    assert runner._ev_spec.departure_step == 6
    assert coordinator.ev_charge_now is True


def test_cable_removal_clears_charge_now(monkeypatch):
    runner, coordinator = _runner(monkeypatch, connected=False)
    runner._with_ev(coordinator, NOW, _Inp(_P()))
    assert coordinator.ev_charge_now is False


def test_target_reached_clears_charge_now(monkeypatch):
    options = {
        **OPTS,
        "ev_soc_entity": "sensor.x",
        "ev_battery_kwh": 50.0,
        "ev_target_soc": 0.8,
    }
    runner, coordinator = _runner(monkeypatch, options=options)
    monkeypatch.setattr(
        ems_runner,
        "read_ev_state",
        lambda *a: EvState(True, soc=90.0, soc_health="ok"),
    )
    runner._with_ev(coordinator, NOW, _Inp(_P()))
    assert runner._ev_spec.required_kwh == 0.0
    assert coordinator.ev_charge_now is False


@pytest.mark.parametrize("state", ["suspected", "partial", "confirmed", "recovering"])
def test_charge_now_stays_blocked_by_outage_rule(monkeypatch, state):
    runner, coordinator = _runner(monkeypatch, outage=state)
    result = runner._with_ev(coordinator, NOW, _Inp(_P()))
    assert result.problem.loads == ()
    assert runner._ev_spec is None
    assert runner.ev_reason == "outage"
    shadow = runner._ev_device_plan(NOW, SimpleNamespace(plan=None))
    assert shadow.intent.on is False
    # The request is kept: it resumes by itself once the state is normal.
    assert coordinator.ev_charge_now is True
    coordinator.data = {"outage": {"state": "normal"}}
    assert len(runner._with_ev(coordinator, NOW, _Inp(_P())).problem.loads) == 1


def test_switch_sets_and_clears_flag_in_memory():
    coordinator = SimpleNamespace(
        ev_charge_now=False, entry=SimpleNamespace(entry_id="e1", title="t")
    )
    switch = AlphaEmsEvChargeNowSwitch(coordinator)
    switch.async_write_ha_state = lambda: None
    assert switch.is_on is False
    assert switch.unique_id == "e1_ev_charge_now"
    asyncio.run(switch.async_turn_on())
    assert switch.is_on is True and coordinator.ev_charge_now is True
    asyncio.run(switch.async_turn_off())
    assert switch.is_on is False


def test_new_coordinator_defaults_off():
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    assert "self.ev_charge_now: bool = False" in __import__("inspect").getsource(
        AlphaEmsCoordinator.__init__
    )


def _restored_switch(last_state):
    """A fresh coordinator and switch, as after a restart, with a stored state."""
    from homeassistant.core import State

    coordinator = SimpleNamespace(
        ev_charge_now=False,
        entry=SimpleNamespace(entry_id="e1", title="t"),
        async_add_listener=lambda *a, **k: lambda: None,
        data=None,
        hass=None,
    )
    switch = AlphaEmsEvChargeNowSwitch(coordinator)
    switch.async_write_ha_state = lambda: None
    switch.async_on_remove = lambda *a: None

    async def _last():
        return None if last_state is None else State("switch.x", last_state)

    switch.async_get_last_state = _last
    return coordinator, switch


async def _restore(switch):
    await switch.async_added_to_hass()


def test_ac1_on_before_restart_is_on_after_restart_while_connected(monkeypatch):
    coordinator, switch = _restored_switch("on")
    asyncio.run(_restore(switch))
    assert coordinator.ev_charge_now is True and switch.is_on is True
    runner, _ = _runner(monkeypatch, connected=True)
    runner._with_ev(coordinator, NOW, _Inp(_P()))
    assert coordinator.ev_charge_now is True


def test_ac2_unplugged_during_downtime_is_off_on_first_cycle(monkeypatch):
    coordinator, switch = _restored_switch("on")
    asyncio.run(_restore(switch))
    assert coordinator.ev_charge_now is True
    runner, _ = _runner(monkeypatch, connected=False)
    runner._with_ev(coordinator, NOW, _Inp(_P()))
    assert coordinator.ev_charge_now is False and switch.is_on is False


@pytest.mark.parametrize("last", ["off", "unavailable", None])
def test_ac3_off_before_restart_stays_off(last):
    coordinator, switch = _restored_switch(last)
    asyncio.run(_restore(switch))
    assert coordinator.ev_charge_now is False and switch.is_on is False


def test_ac4_shadow_restored_on_makes_zero_service_calls(monkeypatch):
    coordinator, switch = _restored_switch("on")
    asyncio.run(_restore(switch))
    calls = []
    coordinator.hass = SimpleNamespace(
        services=SimpleNamespace(async_call=lambda *a, **k: calls.append(a))
    )
    coordinator.data = {"outage": {"state": "normal"}}
    options = {**OPTS, "ev_control_stage": "shadow"}
    monkeypatch.setattr(ems_runner, "ev_options", lambda c: options)
    monkeypatch.setattr(ems_runner, "read_ev_state", lambda *a: EvState(True, soc=None))
    runner = ems_runner.ShadowRunner()
    result = runner._with_ev(coordinator, NOW, _Inp(_P()))
    assert result.problem.loads == ()
    assert calls == []
    assert runner._ev_device_plan(NOW, SimpleNamespace(plan=None)).intent.on is False


# #3950: charge-now overrides the price plan, through the real runner round ----
def _coord_cn(charge_now=True, options=None):
    from .test_ev_shadow import _coord

    coord = _coord(options=options)
    coord.ev_charge_now = charge_now
    return coord


def _pricey_now(delta=5.0, first=40, last=60):
    """The default view with the quarters from 10:00 on made very expensive."""
    from dataclasses import replace

    from .test_ems_shadow_runner import TODAY, _view

    view = _view()
    fc = view.price_forecasts[TODAY]
    ivs = tuple(
        replace(
            i,
            import_price_eur_kwh=i.import_price_eur_kwh + delta,
            market_price_eur_kwh=i.market_price_eur_kwh + delta,
        )
        if first <= n < last
        else i
        for n, i in enumerate(fc.intervals)
    )
    forecasts = {**view.price_forecasts, TODAY: replace(fc, intervals=ivs)}
    return replace(view, price_forecasts=forecasts)


def _round(coord, now=NOW, view=None):
    asyncio.run(coord.ems_shadow.async_run(coord, now, view or _pricey_now()))
    return coord.ems_shadow.ev_plan


def test_3950_ac1_charge_now_is_continuous_until_target_despite_prices():
    from datetime import timedelta

    coord = _coord_cn()
    on = []
    for q in range(6):  # 10 kWh at 7 kW: five full quarters plus a 5 kW one
        plan = _round(coord, NOW + timedelta(minutes=15 * q))
        on.append((plan.intent.on, plan.planned_kw))
    assert [o for o, _ in on] == [True] * 6
    assert [kw for _, kw in on][:5] == [7.0] * 5
    # Control: without charge-now the same expensive series is not charged now.
    ctrl = _coord_cn(charge_now=False)
    plan = _round(ctrl)
    assert plan.intent.on is False and plan.planned_kw == 0.0


def test_3950_ac2_intent_never_exceeds_16_a_and_11_kw():
    from datetime import timedelta

    from custom_components.alpha_ems_manager.ems.execution.ev_executor import (
        executor_decision,
    )

    from .test_ems_ev_bridge import OPTS as BRIDGE_OPTS

    coord = _coord_cn(options={**BRIDGE_OPTS, "ev_power_max_w": 30000.0})
    for q in range(4):
        plan = _round(coord, NOW + timedelta(minutes=15 * q))
        assert plan.intent.on and plan.planned_kw > 11.0  # the plan asks for more
        assert plan.intent.limit_w <= 11000.0 + 1e-6
        assert plan.intent.limit_a <= 16.0 + 1e-6
        assert executor_decision(plan.intent).current_a <= 16.0 + 1e-6


def test_3950_ac3_battery_guard_input_covers_exactly_the_charge_now_quarters(
    monkeypatch,
):
    runner, coordinator = _runner(monkeypatch, outage="normal")
    problem = runner._with_ev(coordinator, NOW, _Inp(_P())).problem
    guard = problem.discharge_house_only_steps  # input of the #3862 guard
    assert tuple(guard[:8]) == (True,) * 6 + (False,) * 2
    assert sum(guard) == runner._ev_spec.departure_step == 6
    # Control: charge-now off keeps the guard on the (later) price-plan quarters.
    coordinator.ev_charge_now = False
    off = runner._with_ev(coordinator, NOW, _Inp(_P())).problem
    assert tuple(off.discharge_house_only_steps) != tuple(guard)


def test_3950_ac4_switching_off_restores_the_price_plan_next_cycle():
    from datetime import timedelta

    coord = _coord_cn()
    assert _round(coord).intent.on is True
    coord.ev_charge_now = False
    plan = _round(coord, NOW + timedelta(minutes=1))
    assert coord.ems_shadow.ev_last_replan == "spec"
    # Expensive now, cheaper later: the price plan waits.
    assert plan.planned_kw == 0.0
    # The anti-flap dwell (one quarter) still holds the old intent; after it the
    # charger follows the price plan and waits.
    assert _round(coord, NOW + timedelta(minutes=16)).intent.on is False


def test_3950_ac5_unplug_turns_charge_now_off_and_plan_goes_idle(monkeypatch):
    runner, coordinator = _runner(monkeypatch, connected=False)
    runner._with_ev(coordinator, NOW, _Inp(_P()))
    assert coordinator.ev_charge_now is False
    assert runner._ev_spec is None
    assert runner._ev_device_plan(NOW, SimpleNamespace(plan=None)).intent.on is False


def test_3950_ac5_target_reached_turns_charge_now_off(monkeypatch):
    options = {
        **OPTS,
        "ev_soc_entity": "sensor.x",
        "ev_battery_kwh": 50.0,
        "ev_target_soc": 0.8,
    }
    runner, coordinator = _runner(monkeypatch, options=options)
    monkeypatch.setattr(
        ems_runner,
        "read_ev_state",
        lambda *a: EvState(True, soc=90.0, soc_health="ok"),
    )
    runner._with_ev(coordinator, NOW, _Inp(_P()))
    assert coordinator.ev_charge_now is False
    assert runner._ev_spec.required_kwh == 0.0
    shadow = runner._ev_device_plan(NOW, SimpleNamespace(plan=None))
    assert shadow.intent.on is False


def test_manual_charge_now_is_unchanged_while_awaiting_authorization():
    import asyncio

    from .test_ems_ev_bridge import OPTS as BRIDGE_OPTS
    from .test_ev_shadow import _coord

    outcomes = []
    for state in ("on", "awaiting_authorization"):
        coord = _coord(state, options={**BRIDGE_OPTS, "ev_control_stage": "shadow"})
        coord.control_mode = "active"
        coord.own_contexts = None
        coord.ev_charge_now = True
        runner = coord.ems_shadow
        assert asyncio.run(runner._write_ev_manual(coord)) is True
        outcomes.append(
            (
                runner.ev_write.last_result,
                coord.hass.services.async_call.call_count,
                runner._ev_manual_active,
            )
        )
    assert outcomes[0] == outcomes[1]
