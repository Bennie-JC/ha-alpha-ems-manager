"""EV charge-now: LP input only, capped at the deliverable energy, gated."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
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
    # Charge stop bound off: these tests pin the plan without it.
    "ev_charge_stop_time": "",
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


def _runner(monkeypatch, *, connected=True, outage=None, options=OPTS, stage="live"):
    options = {**options, "ev_control_stage": stage}  # shadow adds no LP load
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


def _capped_runner(monkeypatch, stage, options=None, **kw):
    opts = {**OPTS, "grid_connection_a_per_phase": 25, **(options or {})}
    runner, coordinator = _runner(monkeypatch, options=opts, **kw)
    monkeypatch.setattr(
        ems_runner,
        "ev_options",
        lambda c: {**opts, "ev_control_stage": stage},
    )
    return runner, coordinator


@pytest.mark.parametrize("stage", ["off", "shadow", "live"])
@pytest.mark.parametrize("connected", [True, False])
def test_cap_applies_in_every_stage(monkeypatch, stage, connected):
    runner, coordinator = _capped_runner(monkeypatch, stage, connected=connected)
    result = runner._with_ev(coordinator, NOW, _Inp(_P(), _P(steps=4)))
    limit = ems_runner.effective_grid_import_limit_kw(
        {"grid_connection_a_per_phase": 25}
    )
    assert limit is not None
    assert result.problem.max_import_kw == limit
    assert result.fallback_problem.max_import_kw == limit


def test_cap_applies_without_ev_spec_and_in_outage(monkeypatch):
    runner, coordinator = _capped_runner(monkeypatch, "shadow", outage="outage")
    result = runner._with_ev(coordinator, NOW, _Inp(_P(), _P(steps=4)))
    assert result.problem.max_import_kw is not None
    assert result.fallback_problem.max_import_kw == result.problem.max_import_kw
    runner, coordinator = _capped_runner(
        monkeypatch, "live", options={"ev_planning_enabled": False}
    )
    result = runner._with_ev(coordinator, NOW, _Inp(_P(), _P(steps=4)))
    assert runner._ev_spec is None
    assert result.problem.max_import_kw is not None


@pytest.mark.parametrize("stage", ["off", "shadow", "live"])
def test_no_limit_returns_the_same_objects(monkeypatch, stage):
    # A disconnected car gives no EV spec, so no stage rebuilds the problems.
    runner, coordinator = _runner(monkeypatch, connected=False)
    monkeypatch.setattr(
        ems_runner, "ev_options", lambda c: {**OPTS, "ev_control_stage": stage}
    )
    inputs = _Inp(_P(), _P(steps=4))
    result = runner._with_ev(coordinator, NOW, inputs)
    assert result is inputs
    assert result.problem is inputs.problem
    assert result.fallback_problem is inputs.fallback_problem
    assert result.problem.max_import_kw is None
    assert result.fallback_problem.max_import_kw is None


def test_live_without_limit_adds_the_ev_but_sets_no_cap(monkeypatch):
    runner, coordinator = _runner(monkeypatch)
    result = runner._with_ev(coordinator, NOW, _Inp(_P(), _P(steps=4)))
    assert len(result.problem.loads) == 1
    assert result.problem.max_import_kw is None
    assert result.fallback_problem.max_import_kw is None


def test_live_with_only_ev_limit_uses_it(monkeypatch):
    opts = {**OPTS, ev_c.CONF_EV_GRID_IMPORT_LIMIT_KW: 5.0}
    runner, coordinator = _runner(monkeypatch, options=opts)
    result = runner._with_ev(coordinator, NOW, _Inp(_P(), _P(steps=4)))
    assert result.problem.max_import_kw == 5.0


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


# --- #4266: the stop check sees the session-energy SoC estimate -------------

SINCE = datetime(2027, 1, 5, 8, 0, tzinfo=TZ)  # session start, 127 min before NOW
FROZEN_AT = datetime(2027, 1, 5, 6, 0, tzinfo=TZ)  # car SoC unchanged since then
_EST_OPTS = {
    **OPTS,
    "ev_soc_entity": "sensor.x",
    "ev_battery_kwh": 50.0,
    "ev_charge_efficiency": 1.0,  # 0.5 kWh per SoC point
    "ev_charge_limit_entity": "number.limit",
    "ev_target_soc": 0.8,
}


def _frozen_state(*, soc=60.0, limit=80.0, session_kwh=11.0, charging=True):
    return EvState(
        True,
        soc=soc,
        soc_health="ok",
        car_limit=limit,
        charging_now=charging,
        running_since=SINCE if charging else None,
        soc_changed_at=FROZEN_AT,
        energy_kwh=session_kwh,
        energy_changed_at=NOW,
        energy_health="ok",
        power_kw=7.0,
        power_health="ok",
    )


def _run_stop_check(monkeypatch, state, options=_EST_OPTS):
    runner, coordinator = _runner(monkeypatch, options=options)
    monkeypatch.setattr(ems_runner, "read_ev_state", lambda *a: state)
    runner._with_ev(coordinator, NOW, _Inp(_P()))
    return runner, coordinator


def test_4266_ac1_frozen_soc_estimate_reaching_car_limit_clears_flag(monkeypatch):
    # Car SoC frozen at 60 %; 11 kWh in the session is +22 points: 82 % >= 80 %.
    runner, coordinator = _run_stop_check(monkeypatch, _frozen_state())
    assert coordinator.ev_charge_now is False
    assert runner._ev_spec.required_kwh == 0.0


def test_4266_ac1_frozen_soc_without_enough_energy_keeps_flag(monkeypatch):
    # 5 kWh is +10 points: 70 % < 80 %, charging continues.
    _, coordinator = _run_stop_check(monkeypatch, _frozen_state(session_kwh=5.0))
    assert coordinator.ev_charge_now is True


def test_4266_ac2_car_limit_100_never_stops_at_80(monkeypatch):
    # Estimate 80 % exactly (10 kWh), car limit 100 %: still charging.
    runner, coordinator = _run_stop_check(
        monkeypatch, _frozen_state(limit=100.0, session_kwh=10.0)
    )
    assert coordinator.ev_charge_now is True
    assert runner._ev_spec.required_kwh > 0.0


@pytest.mark.parametrize("soc", [60.0, 80.0, 90.0])
@pytest.mark.parametrize("with_required_kwh", [True, False])
@pytest.mark.parametrize("with_limit", [True, False])
def test_4266_ac3_no_estimate_equals_unchanged_function(
    monkeypatch, soc, with_required_kwh, with_limit
):
    # No session energy: no estimate. The flag and the reason must equal what the
    # unchanged ev_spec_from_state gives for the same state.
    options = dict(_EST_OPTS)
    if not with_required_kwh:
        options.pop("ev_required_energy_kwh")
    if not with_limit:
        options.pop("ev_charge_limit_entity")
    state = _frozen_state(soc=soc, session_kwh=0.0, charging=False)
    runner, coordinator = _run_stop_check(monkeypatch, state, options)
    ref = ev_spec_from_state(
        {**options, "ev_control_stage": "live"},
        replace(state, charge_now=True),
        NOW,
        steps=96,
        step_hours=0.25,
        plan_while_awaiting_authorization=False,
    )
    stops = ref.reason == ev_c.REASON_ALREADY_AT_TARGET or (
        ref.spec is not None and ref.spec.required_kwh <= 1e-6
    )
    assert coordinator.ev_charge_now is (not stops)
    assert runner.ev_reason == ref.reason


# --- #4434: Control Mode trial makes no manual write and says why ------------


def _trial_setup(monkeypatch, *, stage="shadow", connected=True, mode="trial"):
    from .test_ev_manual_charge import _setup, _shadow_options

    opts = _shadow_options()
    if stage != "shadow":
        opts["ev_control_stage"] = stage
    return _setup(monkeypatch, options=opts, connected=connected, mode=mode)


def _trial_cycle(runner, coord):
    asyncio.run(runner._write_ev(coord))


@pytest.mark.parametrize("stage", ["shadow", "live"])
def test_4434_ac1_ac2_trial_makes_no_call_and_names_the_reason(monkeypatch, stage):
    coord, runner, _ = _trial_setup(monkeypatch, stage=stage)
    _trial_cycle(runner, coord)
    assert coord.hass.services.async_call.await_args_list == []
    assert coord.ev_charge_now is False
    assert runner.ev_takeover_failure == "mode_trial"
    assert runner.ev_write.last_result.status == "skipped"
    assert runner.ev_write.last_result.detail == "mode_trial"
    assert runner._ev_manual_active is False
    assert runner._ev_manual_stop_pending is False
    switch = AlphaEmsEvChargeNowSwitch.__new__(AlphaEmsEvChargeNowSwitch)
    switch.coordinator = SimpleNamespace(ems_shadow=runner)
    assert switch.extra_state_attributes == {"takeover_failure": "mode_trial"}


def test_4434_ac3_trial_unplugged_keeps_ev_not_connected(monkeypatch):
    coord, runner, _ = _trial_setup(monkeypatch, connected=False)
    _trial_cycle(runner, coord)
    assert coord.hass.services.async_call.await_args_list == []
    assert runner.ev_write.last_result.detail == "ev_not_connected"
    assert runner.ev_takeover_failure is None


def test_4434_ac3_trial_restored_on_unplugged_makes_no_call(monkeypatch):
    coord, runner, _ = _trial_setup(monkeypatch, connected=False)
    coord.ev_charge_now_restored = True
    _trial_cycle(runner, coord)
    assert coord.hass.services.async_call.await_args_list == []
    assert coord.ev_charge_now is False


def test_4434_ac5_back_to_active_clears_the_reason(monkeypatch):
    coord, runner, _ = _trial_setup(monkeypatch)
    _trial_cycle(runner, coord)
    assert runner.ev_takeover_failure == "mode_trial"
    coord.control_mode = "active"
    _trial_cycle(runner, coord)
    assert runner.ev_takeover_failure is None
    assert coord.ev_charge_now is False


def _deducted_cap(monkeypatch, state, stage="shadow", limit=15.525):
    options = {**OPTS, ev_c.CONF_EV_GRID_IMPORT_LIMIT_KW: limit}
    runner, coordinator = _runner(monkeypatch, options=options, stage=stage)
    monkeypatch.setattr(ems_runner, "read_ev_state", lambda *a: state)
    result = runner._with_ev(coordinator, NOW, _Inp(_P(), _P(steps=4)))
    return result, runner


def _car(**kw):
    base = {"connected": True, "charging_now": True, "power_health": "ok"}
    return EvState(**{"power_kw": 10.4, **base, **kw})


def test_4427_ac1_shadow_deducts_measured_power_on_problem_and_fallback(
    monkeypatch,
):
    result, runner = _deducted_cap(monkeypatch, _car(), limit=15.525)
    assert result.problem.max_import_kw == pytest.approx(5.125)
    assert result.fallback_problem.max_import_kw == pytest.approx(5.125)
    assert runner._ev_import_deduct_kw == pytest.approx(10.4)


def test_4427_ac2_live_stage_deducts_nothing(monkeypatch):
    result, runner = _deducted_cap(monkeypatch, _car(), stage="live")
    assert result.problem.max_import_kw == pytest.approx(15.525)
    assert runner._ev_import_deduct_kw == 0.0


@pytest.mark.parametrize(
    "state",
    [
        _car(power_kw=None),
        _car(power_health="stale"),
        _car(power_health="unavailable"),
        _car(power_health=None),
        _car(charging_now=False),
        _car(power_kw=0.0),
        _car(power_kw=-1.0),
        _car(power_kw=float("nan")),
        None,
    ],
)
def test_4427_ac3_no_deduction_without_a_fresh_charging_reading(monkeypatch, state):
    result, runner = _deducted_cap(monkeypatch, state)
    assert result.problem.max_import_kw == pytest.approx(15.525)
    assert runner._ev_import_deduct_kw == 0.0


def test_4427_ac4_deduction_above_the_limit_floors_at_zero(monkeypatch):
    result, _ = _deducted_cap(monkeypatch, _car(power_kw=20.0))
    assert result.problem.max_import_kw == 0.0
    assert result.fallback_problem.max_import_kw == 0.0


def test_4427_no_limit_stays_uncapped(monkeypatch):
    runner, coordinator = _runner(monkeypatch, stage="shadow")
    monkeypatch.setattr(ems_runner, "read_ev_state", lambda *a: _car())
    result = runner._with_ev(coordinator, NOW, _Inp(_P()))
    assert result.problem.max_import_kw is None


def test_4427_stale_reading_through_the_real_reader(monkeypatch):
    """Real ``read_ev_state``: a 2000 s old power state is not deducted."""
    from datetime import timedelta

    options = {
        **OPTS,
        "ev_power_entity": "sensor.ev_p",
        "ev_state_entity": "sensor.ev_s",
        "ev_grid_import_limit_kw": 15.525,
        "ev_control_stage": "shadow",
    }
    monkeypatch.setattr(ems_runner, "ev_options", lambda c: options)

    def run(age_s):
        def get(entity):
            if entity == "sensor.ev_s":
                return SimpleNamespace(
                    state="charging", attributes={}, last_changed=NOW
                )
            at = NOW - timedelta(seconds=age_s)
            return SimpleNamespace(
                state="10.4",
                attributes={"unit_of_measurement": "kW"},
                last_updated=at,
                last_changed=at,
            )

        hass = SimpleNamespace(states=SimpleNamespace(get=get))
        coord = SimpleNamespace(data=None, ev_charge_now=False, hass=hass)
        runner = ems_runner.ShadowRunner()
        result = runner._with_ev(coord, NOW, _Inp(_P()))
        return runner._ev_import_deduct_kw, result.problem.max_import_kw

    assert run(60) == (pytest.approx(10.4), pytest.approx(5.125))
    assert run(2000) == (0.0, pytest.approx(15.525))
