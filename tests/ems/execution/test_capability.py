"""Tests for the pure actuator capability model (invented specs only)."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.execution.capability import (
    ActuatorCapability,
)
from custom_components.alpha_ems_manager.ems.execution.executability import (
    PlanLimits,
)

BATTERY = BatterySpec(
    capacity_kwh=12.0,
    min_soc_frac=0.2,
    max_soc_frac=0.9,
    max_charge_kw=4.0,
    max_discharge_kw=3.5,
)
INVERTER = InverterSpec(max_ac_kw=7.5, curtail_supported=False)


@pytest.fixture
def cap() -> ActuatorCapability:
    return ActuatorCapability.from_specs(BATTERY, INVERTER, 3.0)


def test_values_equal_the_constants(cap):
    assert cap.power_step_kw == const.CONTROL_POWER_STEP_KW
    assert cap.min_command_kw == const.CONTROL_MIN_POWER_KW
    assert cap.max_power_kw == const.CONTROL_MAX_POWER_KW
    assert cap.min_executable_quarter_kwh == const.MIN_EXECUTABLE_QUARTER_KWH
    assert cap.min_controllable_quarter_kwh == const.MIN_CONTROLLABLE_QUARTER_KWH
    assert cap.duration_step_minutes == const.CONTROL_DURATION_STEP_MINUTES
    assert cap.cutoff_min_percent == const.CONTROL_CUTOFF_MIN_PERCENT
    assert cap.cutoff_max_percent == const.CONTROL_CUTOFF_MAX_PERCENT
    assert cap.cutoff_percent_per_bit == const.CONTROL_CUTOFF_PERCENT_PER_BIT
    assert cap.tick_seconds == const.QUARTER_SECONDS
    assert cap.horizon_seconds == const.CONTROL_TICK_ENERGY_HORIZON_SECONDS


def test_row_kinds_and_uncommandable_actions(cap):
    assert set(cap.executable_row_kinds) == {
        const.EXECUTION_INTENT_GRID_CHARGE,
        const.EXECUTION_INTENT_NET_EXPORT,
    }
    assert set(cap.uncommandable_actions) == {"self_consume", "curtail", "target_soc"}


@pytest.mark.parametrize("export", [None, 0.0, 3.0])
def test_plan_limits_equal_from_specs(export):
    cap = ActuatorCapability.from_specs(BATTERY, INVERTER, export)
    assert cap.plan_limits() == PlanLimits.from_specs(BATTERY, INVERTER, export)


def test_capability_is_frozen(cap):
    with pytest.raises(AttributeError):
        cap.power_step_kw = 1.0  # type: ignore[misc]


def test_quantise_below_minimum_is_zero(cap):
    assert cap.quantise_power_kw(0.0) == 0
    assert cap.quantise_power_kw(cap.min_command_kw / 2) == 0
    assert cap.quantise_power_kw(-3.0) == 0
    assert cap.quantise_power_kw(float("nan")) == 0


def test_quantise_rounds_down_on_the_grid(cap):
    assert cap.quantise_power_kw(1.234) == pytest.approx(1.2)
    assert cap.quantise_power_kw(cap.min_command_kw) == pytest.approx(
        cap.min_command_kw
    )


def test_quantise_never_exceeds_max(cap):
    assert cap.quantise_power_kw(cap.max_power_kw * 3) == cap.max_power_kw
    assert cap.quantise_power_kw(float("inf")) == 0


def test_quantise_is_idempotent(cap):
    for i in range(0, 2500):
        kw = i * 0.0137
        once = cap.quantise_power_kw(kw)
        assert cap.quantise_power_kw(once) == once
        assert once <= cap.max_power_kw


def test_quarter_energy_steerable(cap):
    floor = cap.min_controllable_quarter_kwh
    assert cap.quarter_energy_steerable(floor)
    assert cap.quarter_energy_steerable(floor * 2)
    assert not cap.quarter_energy_steerable(floor * 0.9)
    assert not cap.quarter_energy_steerable(0.0)


def test_pv_only_charge_row_kind_only_when_the_gate_is_open():
    closed = ActuatorCapability.from_specs(BATTERY, INVERTER, 3.0)
    default_open = ActuatorCapability.from_specs(
        BATTERY, INVERTER, 3.0, extended_dispatch_open=False
    )
    opened = ActuatorCapability.from_specs(
        BATTERY, INVERTER, 3.0, extended_dispatch_open=True
    )
    assert const.EXECUTION_INTENT_PV_ONLY_CHARGE not in closed.executable_row_kinds
    assert closed.executable_row_kinds == default_open.executable_row_kinds
    assert const.EXECUTION_INTENT_PV_ONLY_CHARGE in opened.executable_row_kinds
    # The gate adds exactly one kind and removes nothing.
    assert set(opened.executable_row_kinds) - set(closed.executable_row_kinds) == {
        const.EXECUTION_INTENT_PV_ONLY_CHARGE
    }


def test_curtail_is_commandable_only_while_the_pv_switch_gate_is_open():
    # #2355: curtail follows the PV-switch flag only, never the extended gate.
    closed = ActuatorCapability.from_specs(BATTERY, INVERTER, None)
    extended = ActuatorCapability.from_specs(
        BATTERY, INVERTER, None, extended_dispatch_open=True
    )
    opened = ActuatorCapability.from_specs(BATTERY, INVERTER, None, pv_switch_open=True)
    assert "curtail" in closed.uncommandable_actions
    assert "curtail" in extended.uncommandable_actions
    assert "curtail" not in opened.uncommandable_actions
    # Everything else stays uncommandable with the gate open.
    assert set(opened.uncommandable_actions) == {"self_consume", "target_soc"}
