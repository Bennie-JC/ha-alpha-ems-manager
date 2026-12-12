"""Tests for the pure plan executability check."""

from __future__ import annotations

import ast
from dataclasses import replace
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.assets.airco import AircoPlan
from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.execution import executability
from custom_components.alpha_ems_manager.ems.execution.ev_quantise import (
    quantise_ev_plan,
)
from custom_components.alpha_ems_manager.ems.execution.executability import (
    AircoLimits,
    BoilerLimits,
    BoilerPlan,
    EvLimits,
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


def test_simultaneous_is_always_an_error() -> None:
    plan = _plan([_step(0), _step(1), _step(2)], simultaneous=(1, 2))
    found = check_plan(plan, LIMITS, [0.1, 0.1, -0.05], DT)
    assert [(v.step, v.severity) for v in found] == [(1, "error"), (2, "error")]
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


EV = EvLimits(min_kw=1.4, max_kw=7.0, max_current_a=10.0)


def _ev(ev_kw, ev=EV):
    plan = _plan([_step(i) for i in range(len(ev_kw))])
    return check_plan(plan, replace(LIMITS, ev=ev), [0.1] * len(ev_kw), DT, ev_kw=ev_kw)


def test_ev_below_min() -> None:
    found = _ev([0.0, 0.5, 2.0])
    assert _codes(found) == [(ViolationCode.EV_BELOW_MIN, 1)]
    assert found[0].severity == "error"


def test_ev_zero_and_minimum_allowed() -> None:
    assert _ev([0.0, 1.4, 0.0]) == []


def test_ev_above_max() -> None:
    found = _ev([0.0, 7.5, 0.0], EvLimits(1.4, 7.0, 20.0))
    assert _codes(found) == [(ViolationCode.EV_ABOVE_MAX, 1)]
    assert found[0].severity == "error"


def test_ev_over_amps() -> None:
    ev = EvLimits(1.4, 11.0, 10.0)
    found = _ev([0.0, 7.0, 0.0, 6.9], ev)
    assert _codes(found) == [(ViolationCode.EV_OVER_AMPS, 1)]
    assert found[0].severity == "error"


def test_ev_target_missed() -> None:
    ev = EvLimits(1.4, 7.0, 32.0, departure_step=4, required_kwh=3.0)
    found = _ev([2.0, 2.0, 0.0, 0.0, 6.0, 6.0], ev)
    assert _codes(found) == [(ViolationCode.EV_TARGET_MISSED, 4)]
    assert found[0].severity == "note"
    met = EvLimits(1.4, 7.0, 32.0, departure_step=4, required_kwh=1.0)
    assert _ev([2.0, 2.0, 0.0, 0.0, 6.0, 6.0], met) == []


def test_ev_target_not_judged() -> None:
    plan = [2.0, 2.0, 0.0, 0.0, 6.0, 6.0]
    for dep, req in ((None, 3.0), (4, None), (4, 0.0), (6, 30.0), (9, 30.0)):
        ev = EvLimits(1.4, 7.0, 32.0, departure_step=dep, required_kwh=req)
        assert _ev(plan, ev) == []


def test_ev_dwell() -> None:
    ev = EvLimits(1.4, 7.0, 32.0, min_dwell_steps=2)
    found = _ev([0.0, 3.0, 0.0, 0.0, 0.0], ev)
    assert _codes(found) == [(ViolationCode.EV_DWELL, 2)]
    assert found[0].severity == "error"
    assert _ev([0.0, 3.0, 3.0, 0.0, 0.0], ev) == []
    assert _ev([3.0, 0.0, 0.0, 0.0], ev) == []
    assert _ev([3.0, 3.05, 2.98, 3.0], ev) == []
    one = EvLimits(1.4, 7.0, 32.0, min_dwell_steps=1)
    assert _ev([0.0, 3.0, 0.0, 3.0, 0.0], one) == []


def test_ev_valid_plan_and_quantised_output() -> None:
    assert _ev([0.0, 3.0, 3.0, 6.9, 0.0]) == []
    raw = [0.0, 1.0, 5.0, 0.5, 4.0, 0.0, 2.0, 0.0]
    quantised, _short = quantise_ev_plan(raw, 1.4, 7.0, len(raw), DT)
    found = _ev(list(quantised))
    assert ViolationCode.EV_BELOW_MIN not in {v.code for v in found}


def test_check_ev_input_mismatch_raises() -> None:
    plan = _plan([_step(0), _step(1)])
    limits = replace(LIMITS, ev=EV)
    with pytest.raises(ValueError, match="ev_kw"):
        check_plan(plan, limits, [0.1] * 2, DT)
    with pytest.raises(ValueError, match="ev_kw"):
        check_plan(plan, limits, [0.1] * 2, DT, ev_kw=[1.4])


def test_check_plan_without_ev_unchanged() -> None:
    plan = _plan([_step(0), _step(1, charge_ac_kwh=5.0), _step(2)])
    base = check_plan(plan, LIMITS, [0.1] * 3, DT)
    assert check_plan(plan, LIMITS, [0.1] * 3, DT, ev_kw=[0.5, 99.0, 1.0]) == base
    assert check_plan(plan, LIMITS, [0.1] * 3, DT, ev_kw=[0.5]) == base


BOILER = BoilerLimits(35.0, 60.0, 2, 30.0, 65.0, legionella_by_step=3)


def _boiler(temp, setpoint=None, lim=BOILER):
    plan = _plan([_step(0), _step(1)])
    return check_plan(
        plan,
        replace(LIMITS, boiler=lim),
        [0.1] * 2,
        1.0,
        boiler=BoilerPlan(tuple(temp), None if setpoint is None else tuple(setpoint)),
    )


def test_boiler_setpoint_range() -> None:
    ok = [40.0, 60.0, 60.0, 35.0]
    assert _boiler([61.0] * 4, ok) == []
    found = _boiler([61.0] * 4, [40.0, 65.0, 34.0])
    assert _codes(found) == [
        (ViolationCode.BOILER_SETPOINT_RANGE, 1),
        (ViolationCode.BOILER_SETPOINT_RANGE, 2),
    ]
    assert {v.severity for v in found} == {"error"}


def test_boiler_temp_band() -> None:
    assert _boiler([30.0, 50.0, 65.0, 61.0]) == []
    found = _boiler([29.0, 50.0, 66.0, 61.0])
    assert _codes(found) == [
        (ViolationCode.BOILER_TEMP_BAND, 0),
        (ViolationCode.BOILER_TEMP_BAND, 2),
    ]


def test_boiler_legionella() -> None:
    found = _boiler([50.0, 55.0, 58.0, 59.0])
    assert _codes(found) == [(ViolationCode.BOILER_LEGIONELLA, 3)]
    assert _boiler([50.0, 55.0, 58.0, 60.0]) == []
    none_lim = replace(BOILER, legionella_by_step=None)
    assert _boiler([50.0] * 4, lim=none_lim) == []
    far = replace(BOILER, legionella_by_step=9)
    assert _boiler([50.0] * 4, lim=far) == []


def test_boiler_changes_per_day() -> None:
    lim = replace(BOILER, legionella_by_step=None)
    two = [40.0, 50.0, 40.0, 40.0]
    assert _boiler([50.0] * 4, two, lim) == []
    three = [40.0, 50.0, 40.0, 50.0]
    found = _boiler([50.0] * 4, three, lim)
    assert _codes(found) == [(ViolationCode.BOILER_CHANGES_PER_DAY, 3)]
    # Small drifts (<= 0.5 C) are not changes.
    assert _boiler([50.0] * 4, [40.0, 40.5, 40.0, 40.5], lim) == []
    # Changes in different 24 h windows are counted separately.
    sp = [40.0] * 48
    for t in (1, 2, 25, 26):
        sp[t] = 50.0 if sp[t - 1] == 40.0 else 40.0
    assert _boiler([50.0] * 4, sp, lim) == []


def test_boiler_plan_without_setpoints() -> None:
    lim = replace(BOILER, legionella_by_step=None)
    assert _boiler([50.0] * 4, None, lim) == []


def test_check_plan_without_boiler_unchanged() -> None:
    plan = _plan([_step(0), _step(1, charge_ac_kwh=5.0), _step(2)])
    base = check_plan(plan, LIMITS, [0.1] * 3, DT)
    bad = BoilerPlan((0.0,), (99.0,))
    assert check_plan(plan, LIMITS, [0.1] * 3, DT, boiler=bad) == base
    with pytest.raises(ValueError, match="boiler"):
        check_plan(plan, replace(LIMITS, boiler=BOILER), [0.1] * 3, DT)


def _airco_plan(heat, cool, slack=None):
    n = len(heat)
    return AircoPlan(
        tuple(h + c for h, c in zip(heat, cool, strict=True)),
        (22.0,) * (n + 1),
        tuple(slack) if slack is not None else (0.0,) * (n + 1),
        (0.0,) * n,
        False,
        None,
        tuple(heat),
        tuple(cool),
    )


def _airco(plan, lim=None):
    lim = lim or AircoLimits()
    return check_plan(
        _plan([_step(0), _step(1)]),
        replace(LIMITS, airco=lim),
        [0.1] * 2,
        1.0,
        airco=plan,
    )


def test_airco_heat_and_cool() -> None:
    assert _airco(_airco_plan([1.0, 0.0], [0.0, 1.0])) == []
    found = _airco(_airco_plan([1.0, 1.0], [0.0, 0.5]))
    assert [(v.code, v.step) for v in found] == [(ViolationCode.AIRCO_HEAT_AND_COOL, 1)]


def test_airco_mode_gated() -> None:
    plan = _airco_plan([1.0, 0.0], [0.0, 1.0])
    assert _airco(plan, AircoLimits(heat_allowed=(True, True))) == []
    found = _airco(plan, AircoLimits(heat_allowed=(False, True)))
    assert [(v.code, v.step) for v in found] == [(ViolationCode.AIRCO_MODE_GATED, 0)]
    assert _airco(plan, AircoLimits(cool_allowed=(False, True))) == []
    found = _airco(plan, AircoLimits(cool_allowed=(True, False)))
    assert [(v.code, v.step) for v in found] == [(ViolationCode.AIRCO_MODE_GATED, 1)]


def test_airco_band() -> None:
    at_tol = _airco_plan([0.0, 0.0], [0.0, 0.0], (0.0, 1e-6, 0.0))
    assert _airco(at_tol) == []
    found = _airco(_airco_plan([0.0, 0.0], [0.0, 0.0], (0.0, 0.5, 0.2)))
    assert [(v.code, v.step) for v in found] == [(ViolationCode.AIRCO_BAND, 1)]
    assert "0.5" in found[0].detail and "2 step" in found[0].detail


def test_airco_valid_plan() -> None:
    assert _airco(_airco_plan([1.0, 0.0], [0.0, 0.0])) == []


def test_airco_plan_without_split() -> None:
    plan = replace(_airco_plan([1.0, 1.0], [1.0, 1.0]), heat_kw=(), cool_kw=())
    lim = AircoLimits(heat_allowed=(False, False), cool_allowed=(False, False))
    assert _airco(plan, lim) == []


def test_check_plan_without_airco_unchanged() -> None:
    plan = _plan([_step(0), _step(1, charge_ac_kwh=5.0), _step(2)])
    base = check_plan(plan, LIMITS, [0.1] * 3, DT)
    bad = _airco_plan([1.0], [1.0], (9.0, 9.0))
    assert check_plan(plan, LIMITS, [0.1] * 3, DT, airco=bad) == base
    with pytest.raises(ValueError, match="airco"):
        check_plan(plan, replace(LIMITS, airco=AircoLimits()), [0.1] * 3, DT)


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


def test_battery_dwell_and_transition_violations():
    plan_ = _plan(
        [
            _step(0, charge_ac_kwh=0.5),
            _step(1, charge_ac_kwh=0.5),
            _step(2, export_kwh=1.0, discharge_ac_kwh=1.0),
            _step(3),
            _step(4, charge_ac_kwh=0.5),
        ]
    )
    wanted = {ViolationCode.BATTERY_DWELL, ViolationCode.BATTERY_TRANSITION}
    limits = replace(LIMITS, battery_min_dwell_steps=2)
    got = [
        (v.code, v.step)
        for v in check_plan(plan_, limits, [0.0] * 5, DT)
        if v.code in wanted
    ]
    assert got == [
        (ViolationCode.BATTERY_TRANSITION, 2),
        (ViolationCode.BATTERY_DWELL, 3),
        (ViolationCode.BATTERY_DWELL, 4),
    ]
    assert not [v for v in check_plan(plan_, LIMITS, [0.0] * 5, DT) if v.code in wanted]
