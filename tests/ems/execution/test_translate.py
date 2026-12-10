from __future__ import annotations

from datetime import UTC, datetime, timedelta

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager.dispatch import mode_for
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.execution import translate as t
from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)
from custom_components.alpha_ems_manager.execution import admit_plan, parse_target

NOW = datetime(2026, 12, 9, 10, 7, tzinfo=UTC)


def step(i, imp=0.0, exp=0.0, ch=0.0, dis=0.0, curt=0.0):
    return StepPlan(i, imp, exp, ch, dis, 0.0, curt, 0.0, 5.0, 0.0)


def plan(*steps):
    return PlanResult(
        "optimal",
        0.0,
        ObjectiveBreakdown(0, 0, 0, 0, 0, 0),
        tuple(steps),
        5.0,
        0.0,
        0.0,
    )


def test_charge_row_admitted_and_mode_two():
    rows = t.plan_to_quarter_rows(plan(step(0, imp=1.0, ch=0.9)), NOW)
    assert rows[0].start == datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
    assert rows[0].not_executable is None
    d = b.rows_to_target_dict(rows, plan_id="p1", issued_at=NOW)
    target = parse_target(d)
    assert target is not None
    admitted = admit_plan(target, run=None, now=NOW)
    assert admitted is not None and admitted.rows[0].executable
    assert admitted.rows[0].battery_kwh == 0.9
    choice = mode_for(rows[0].action, signed_power_kw=-admitted.rows[0].desired_grid_kw)
    assert choice.mode == 2 and choice.executable is True


def test_unsupported_and_sub_minimum_rows():
    rows = t.plan_to_quarter_rows(
        plan(
            step(0, dis=1.0),
            step(1, exp=1.0),
            step(2, curt=0.5),
            step(3, imp=0.02, ch=0.02),
            step(4),
            step(5, dis=1.0, exp=0.8),
        ),
        NOW,
    )
    assert [r.action for r in rows] == [
        t.ACTION_SELF_CONSUME,
        t.ACTION_HOLD,
        t.ACTION_CURTAIL,
        t.ACTION_CHARGE,
        t.ACTION_HOLD,
        t.ACTION_EXPORT,
    ]
    assert [r.not_executable for r in rows] == [
        t.SELF_CONSUME,
        t.PV_EXPORT,
        t.NOT_SUPPORTED,
        t.BELOW_MINIMUM,
        t.NO_CHARGE,
        None,
    ]
    assert rows[1].start == rows[0].start + timedelta(minutes=15)
    assert all(
        mode_for(r.action, signed_power_kw=-1.0).executable is False
        for r in rows
        if r.action != t.ACTION_CHARGE
    )
    export = [r for r in rows if r.action == t.ACTION_EXPORT]
    assert all(
        mode_for(r.action, signed_power_kw=-1.0).executable is False for r in export
    )
    assert b.rows_to_target_dict((), plan_id="x", issued_at=NOW) is None
    d = b.rows_to_target_dict(rows, plan_id="p", issued_at=NOW)
    assert d["battery_target_kwh"] == 0.0
    # Only the executable export row (step 5) is left once parsed back.
    assert not any(r.executable for r in parse_target(d).quarter_schedule[:5])


BAT = BatterySpec(
    capacity_kwh=10.0,
    min_soc_frac=0.0,
    max_soc_frac=1.0,
    bands=(EfficiencyBand(5.0, 0.95, 0.95),),
    wear_eur_per_dc_kwh=0.02,
)
N = 8


def _solved_rows(**kw):
    base = {
        "steps": N,
        "step_h": 0.25,
        "import_price": [0.1] * 4 + [0.5] * 4,
        "export_price": [0.05] * N,
        "load_kwh": [0.2] * N,
        "pv_kwh": [0.0] * N,
        "battery": BAT,
        "inverter": InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        "soc0_kwh": 2.0,
    }
    base.update(kw)
    result = solve_plan(Problem(**base))
    assert result.status == "Optimal"
    return t.plan_to_quarter_rows(result, NOW)


def test_translate_classifies_each_action_from_a_solved_plan():
    # Grid charge on a cheap night, then self-consumption with no export price.
    rows = _solved_rows(
        soc0_kwh=0.0, import_price=[0.1] * 4 + [0.6] * 4, load_kwh=[0.5] * N
    )
    assert any(r.action == t.ACTION_CHARGE for r in rows[:4])
    assert any(r.action == t.ACTION_SELF_CONSUME for r in rows[4:])
    # PV-only charge: no grid charging, PV surplus fills the battery.
    rows = _solved_rows(
        allow_grid_charging=False,
        import_price=[0.3] * N,
        pv_kwh=[1.0] * 4 + [0.0] * 4,
        soc0_kwh=0.0,
    )
    pv_charge = [r for r in rows if r.action == t.ACTION_CHARGE]
    assert pv_charge and all(r.grid_authorised_kwh == 0.0 for r in pv_charge)
    # Evening export at a high export price.
    rows = _solved_rows(
        import_price=[0.9] * N, export_price=[0.05] * 4 + [0.8] * 4, soc0_kwh=8.0
    )
    export = [r for r in rows if r.action == t.ACTION_EXPORT]
    assert export, [r.action for r in rows]
    assert all(r.battery_kwh > 0 and r.grid_export_target_kwh > 0 for r in export)
    # Flat prices: nothing to do.
    rows = _solved_rows(import_price=[0.2] * N, soc0_kwh=0.0)
    assert {r.action for r in rows} == {t.ACTION_HOLD}
    assert {r.not_executable for r in rows} == {t.NO_CHARGE}


def test_only_charge_and_export_rows_are_executable():
    rows = t.plan_to_quarter_rows(
        plan(
            step(0, imp=1.0, ch=0.9),
            step(1, dis=1.0, exp=0.8),
            step(2, dis=1.0, exp=0.01),
            step(3, dis=1.0),
            step(4, exp=0.5),
            step(5, curt=0.5),
            step(6),
        ),
        NOW,
    )
    assert [r.not_executable is None for r in rows] == [True, True] + [False] * 5
    assert rows[2].not_executable == t.BELOW_MINIMUM


def test_mixed_discharge_and_export_row_is_export():
    rows = t.plan_to_quarter_rows(
        plan(step(0, dis=1.0, exp=0.8), step(1, dis=1.0)), NOW
    )
    assert rows[0].action == t.ACTION_EXPORT
    assert rows[0].battery_kwh == 1.0
    assert rows[0].grid_export_target_kwh == 0.8
    assert rows[1].action == t.ACTION_SELF_CONSUME
    assert rows[1].battery_kwh == 0.0 and rows[1].grid_export_target_kwh == 0.0


def test_rows_for_intent_marks_other_actions():
    rows = t.plan_to_quarter_rows(
        plan(step(0, imp=1.0, ch=0.9), step(1, dis=1.0, exp=0.8)), NOW
    )
    grid = t.rows_for_intent(rows, "grid_charge")
    assert grid[0] == rows[0] and grid[1].not_executable == t.OTHER_INTENT
    net = t.rows_for_intent(rows, "net_export")
    assert net[0].not_executable == t.OTHER_INTENT and net[1] == rows[1]
