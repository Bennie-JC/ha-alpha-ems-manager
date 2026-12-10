"""Tests for the pure plan executability check."""

from __future__ import annotations

import ast
from dataclasses import replace
from pathlib import Path

from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.execution import executability
from custom_components.alpha_ems_manager.ems.execution.executability import (
    PlanLimits,
    ViolationCode,
    check_plan,
)
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)

DT = 0.25
LIMITS = PlanLimits(10.0, 10.0, 1.0, 9.0, 10.0, 5.0)


def _step(i: int, **kw: float) -> StepPlan:
    base: dict[str, float] = {
        "step": i,
        "import_kwh": 0.0,
        "export_kwh": 0.0,
        "charge_ac_kwh": 0.0,
        "discharge_ac_kwh": 0.0,
        "pv_used_kwh": 0.0,
        "curtailed_kwh": 0.0,
        "spill_kwh": 0.0,
        "soc_kwh": 5.0,
        "stored_energy_value_eur_kwh": 0.0,
    }
    base.update(kw)
    return StepPlan(**base)


def _plan(steps: list[StepPlan], simultaneous: tuple[int, ...] = ()) -> PlanResult:
    zero = dict.fromkeys(ObjectiveBreakdown.__dataclass_fields__, 0.0)
    return PlanResult(
        status="optimal",
        objective_eur=0.0,
        breakdown=ObjectiveBreakdown(**zero),
        steps=tuple(steps),
        end_soc_kwh=5.0,
        curtailed_kwh=0.0,
        forced_spill_kwh=0.0,
        simultaneous_steps=simultaneous,
    )


def _check_one(**kw: float):
    plan = _plan([_step(0), _step(1, **kw), _step(2)])
    return check_plan(plan, LIMITS, [0.1] * 3, DT)


def _codes(found) -> list[tuple[ViolationCode, int]]:
    return [(v.code, v.step) for v in found]


def test_valid_plan_is_clean() -> None:
    found = _check_one(charge_ac_kwh=2.5, pv_used_kwh=2.5, export_kwh=1.25)
    assert found == []


def test_battery_charge_limit() -> None:
    assert _codes(_check_one(charge_ac_kwh=3.0)) == [
        (ViolationCode.BATTERY_CHARGE_LIMIT, 1)
    ]


def test_battery_discharge_limit() -> None:
    # Raise the AC limit so only the discharge limit is hit.
    plan = _plan([_step(0), _step(1, discharge_ac_kwh=3.0)])
    found = check_plan(plan, replace(LIMITS, max_ac_kw=20.0), [0.1] * 2, DT)
    assert _codes(found) == [(ViolationCode.BATTERY_DISCHARGE_LIMIT, 1)]


def test_soc_window() -> None:
    assert _codes(_check_one(soc_kwh=9.5)) == [(ViolationCode.SOC_WINDOW, 1)]
    assert _codes(_check_one(soc_kwh=0.5)) == [(ViolationCode.SOC_WINDOW, 1)]


def test_inverter_ac_limit() -> None:
    # 3.0 kWh PV in 0.25 h = 12 kW > 10 kW; spill reduces the load.
    assert _codes(_check_one(pv_used_kwh=3.0)) == [(ViolationCode.INVERTER_AC_LIMIT, 1)]
    assert _check_one(pv_used_kwh=3.0, spill_kwh=0.5) == []


def test_export_limit() -> None:
    assert _codes(_check_one(export_kwh=1.5)) == [(ViolationCode.EXPORT_LIMIT, 1)]


def test_export_limit_none_means_unlimited() -> None:
    plan = _plan([_step(0, export_kwh=100.0)])
    assert check_plan(plan, replace(LIMITS, max_export_kw=None), [0.1], DT) == []


def test_simultaneous_error_vs_note() -> None:
    plan = _plan([_step(0), _step(1), _step(2)], simultaneous=(1, 2))
    found = check_plan(plan, LIMITS, [0.1, 0.1, -0.05], DT)
    assert [(v.step, v.severity) for v in found] == [(1, "error"), (2, "note")]
    assert {v.code for v in found} == {ViolationCode.SIMULTANEOUS_BATTERY}
    assert check_plan(_plan([_step(0)]), LIMITS, [-1.0], DT) == []


def test_tolerance_boundaries() -> None:
    kw_ok = 10.0 + 5e-7
    kw_bad = 10.0 + 1e-5
    assert _check_one(charge_ac_kwh=kw_ok * DT) == []
    assert _codes(_check_one(charge_ac_kwh=kw_bad * DT)) == [
        (ViolationCode.BATTERY_CHARGE_LIMIT, 1)
    ]
    assert _check_one(soc_kwh=9.0 + 5e-7) == []
    assert _codes(_check_one(soc_kwh=9.0 + 1e-5)) == [(ViolationCode.SOC_WINDOW, 1)]


def test_output_order_is_step_then_code() -> None:
    plan = _plan(
        [_step(0, soc_kwh=9.5, charge_ac_kwh=3.0), _step(1, export_kwh=2.0)],
        simultaneous=(0,),
    )
    found = check_plan(plan, LIMITS, [0.1, 0.1], DT)
    assert _codes(found) == [
        (ViolationCode.BATTERY_CHARGE_LIMIT, 0),
        (ViolationCode.SOC_WINDOW, 0),
        (ViolationCode.SIMULTANEOUS_BATTERY, 0),
        (ViolationCode.EXPORT_LIMIT, 1),
    ]


def test_limits_from_specs() -> None:
    battery = BatterySpec(
        capacity_kwh=20.0,
        min_soc_frac=0.2,
        max_soc_frac=0.9,
        max_charge_kw=5.0,
        max_discharge_kw=4.0,
    )
    inverter = InverterSpec(max_ac_kw=8.0, curtail_supported=True)
    limits = PlanLimits.from_specs(battery, inverter, 4.0)
    assert limits == PlanLimits(5.0, 4.0, 4.0, 18.0, 8.0, 4.0)
    assert PlanLimits.from_specs(battery, inverter, None).max_export_kw is None


def test_executability_module_is_pure() -> None:
    tree = ast.parse(Path(executability.__file__).read_text(encoding="utf-8"))
    banned = {"homeassistant", "custom_components", "datetime", "time", "random"}
    banned |= {"logging"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in banned
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            assert (node.module or "").split(".")[0] not in banned
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id not in {"open", "print"}
