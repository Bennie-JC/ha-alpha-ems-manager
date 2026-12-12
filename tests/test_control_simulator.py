"""Closed-loop control simulator with the real command limits (invented data)."""

from __future__ import annotations

import dataclasses

import pytest

from custom_components.alpha_ems_manager.battery import (
    BatteryRequest,
    build_limits,
    build_state,
    static_reserve,
)
from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.execution.capability import (
    ActuatorCapability,
)
from custom_components.alpha_ems_manager.simulation import (
    DEFAULT_CONTROL_LATENCY_S,
    NOT_STEERABLE_BELOW_MIN_COMMAND,
    NOT_STEERABLE_CUTOFF_REACHED,
    ControlRow,
    ControlSimConfig,
    simulate_commands,
)

CAP = ActuatorCapability.from_specs(
    BatterySpec(capacity_kwh=10.0, max_charge_kw=5.0, max_discharge_kw=5.0),
    InverterSpec(max_ac_kw=8.0, curtail_supported=False),
    None,
)


def _state(soc: float, floor: float = 5.0):
    limits, why = build_limits(
        capacity_kwh=10.0,
        max_charge_kw=5.0,
        max_discharge_kw=5.0,
        round_trip_efficiency_percent=100.0,
    )
    assert limits is not None, why
    state = build_state(soc_percent=soc, limits=limits, reserve=static_reserve(floor))
    assert state is not None
    return state


def _rows(*requests: BatteryRequest) -> list[ControlRow]:
    return [ControlRow(i, r) for i, r in enumerate(requests)]


def _cfg(**kw) -> ControlSimConfig:
    kw.setdefault("latency_s", 0.0)
    return ControlSimConfig(CAP, **kw)


def test_request_below_minimum_command_delivers_nothing():
    res = simulate_commands(_state(50), _rows(BatteryRequest.discharge(0.15)), _cfg())
    q = res.quarters[0]
    assert q.delivered_kwh == 0.0
    assert q.commanded_kw == 0.0
    assert q.not_steerable_reason == NOT_STEERABLE_BELOW_MIN_COMMAND
    assert res.not_steerable == (q,)


def test_request_is_rounded_to_the_step_grid():
    res = simulate_commands(_state(50), _rows(BatteryRequest.charge(0.25)), _cfg())
    q = res.quarters[0]
    assert q.commanded_kw == pytest.approx(0.2)
    assert q.charge_ac_kwh == pytest.approx(0.2 * 0.25)
    assert q.not_steerable_reason is None


def test_latency_reduces_first_quarter_and_zero_latency_delivers_all():
    rows = _rows(BatteryRequest.charge(2.0))
    full = simulate_commands(_state(50), rows, _cfg(latency_s=0.0))
    late = simulate_commands(_state(50), rows, _cfg(latency_s=75.0))
    assert full.quarters[0].charge_ac_kwh == pytest.approx(0.5)
    assert late.quarters[0].charge_ac_kwh == pytest.approx(0.5 * (900 - 75) / 900)


def test_latency_carries_the_previous_command_into_the_next_quarter():
    rows = _rows(BatteryRequest.charge(2.0), BatteryRequest.idle())
    res = simulate_commands(_state(50), rows, _cfg(latency_s=75.0))
    assert res.quarters[1].charge_ac_kwh == pytest.approx(0.5 * 75 / 900)


def test_direction_change_nets_out_during_latency():
    rows = _rows(BatteryRequest.charge(2.0), BatteryRequest.discharge(2.0))
    res = simulate_commands(_state(50), rows, _cfg(latency_s=450.0))
    assert res.quarters[1].delivered_kwh == pytest.approx(0.0, abs=1e-9)


def test_default_latency_is_the_labelled_assumption():
    assert ControlSimConfig(CAP).latency_s == DEFAULT_CONTROL_LATENCY_S == 75.0


def test_cutoff_stops_discharge_and_soc_never_crosses_it():
    rows = _rows(*[BatteryRequest.discharge(4.0)] * 3)
    res = simulate_commands(_state(22), rows, _cfg(cutoff_soc_percent=20.4))
    assert res.cutoff_percent == 20
    assert res.quarters[0].discharge_ac_kwh == pytest.approx(0.2)
    assert res.quarters[0].not_steerable_reason == NOT_STEERABLE_CUTOFF_REACHED
    assert res.quarters[1].delivered_kwh == 0.0
    assert all(s >= 20.0 - 1e-6 for s in res.soc_path)
    assert res.soc_path[-1] == pytest.approx(20.0)


def test_cutoff_stops_charge_at_the_whole_percent():
    rows = _rows(*[BatteryRequest.charge(4.0)] * 2)
    res = simulate_commands(_state(59), rows, _cfg(cutoff_soc_percent=59.6))
    assert res.cutoff_percent == 60
    assert all(s <= 60.0 + 1e-6 for s in res.soc_path)
    assert res.quarters[0].charge_ac_kwh == pytest.approx(0.1)


def test_cutoff_is_clamped_to_the_capability_range():
    low = _cfg(cutoff_soc_percent=1.0)
    high = _cfg(cutoff_soc_percent=250.0)
    assert low.cutoff_whole_percent == CAP.cutoff_min_percent
    assert high.cutoff_whole_percent == CAP.cutoff_max_percent
    assert _cfg().cutoff_whole_percent is None
    assert _cfg(cutoff_soc_percent=float("nan")).cutoff_whole_percent is None


def test_battery_floor_still_applies_without_a_cutoff():
    rows = _rows(BatteryRequest.discharge(4.0))
    res = simulate_commands(_state(5.2), rows, _cfg())
    assert res.quarters[0].discharge_ac_kwh == pytest.approx(0.02)
    assert res.soc_path[-1] == pytest.approx(5.0)


def test_limits_come_from_the_capability_not_a_copy():
    coarse = dataclasses.replace(CAP, power_step_kw=0.5, min_command_kw=1.0)
    cfg = ControlSimConfig(coarse, latency_s=0.0)
    res = simulate_commands(_state(50), _rows(BatteryRequest.charge(1.4)), cfg)
    assert res.quarters[0].commanded_kw == pytest.approx(1.0)
    res = simulate_commands(_state(50), _rows(BatteryRequest.charge(0.9)), cfg)
    assert res.quarters[0].not_steerable_reason == NOT_STEERABLE_BELOW_MIN_COMMAND
    assert cfg.command_duration_minutes % CAP.duration_step_minutes == 0
    assert cfg.command_duration_minutes == 15


def test_latency_is_clamped_to_one_quarter():
    assert _cfg(latency_s=-5.0).effective_latency_s == 0.0
    assert _cfg(latency_s=5000.0).effective_latency_s == 900.0
    assert _cfg(latency_s=float("nan")).effective_latency_s == 0.0


def test_two_runs_are_equal_and_input_state_is_untouched():
    state = _state(40)
    rows = _rows(
        BatteryRequest.charge(1.33),
        BatteryRequest.discharge(2.07),
        BatteryRequest.idle(),
        BatteryRequest.discharge(0.1),
    )
    cfg = _cfg(latency_s=75.0, cutoff_soc_percent=30.0)
    assert simulate_commands(state, rows, cfg) == simulate_commands(state, rows, cfg)
    assert state.soc_percent == pytest.approx(40.0)


def test_empty_plan_gives_an_empty_result():
    res = simulate_commands(_state(40), [], _cfg())
    assert res.quarters == () and res.soc_path == () and res.not_steerable == ()
    assert res.start_soc_percent == pytest.approx(40.0)


def test_idle_rows_are_steerable_and_deliver_nothing():
    res = simulate_commands(_state(40), _rows(BatteryRequest.idle()), _cfg())
    assert res.quarters[0].delivered_kwh == 0.0
    assert res.quarters[0].not_steerable_reason is None
