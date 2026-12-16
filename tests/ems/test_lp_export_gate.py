"""Planner export gate (#2416): no battery-to-grid export while refused. Synthetic."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.execution.export_gate import (
    battery_export_plannable,
)
from custom_components.alpha_ems_manager.ems.execution.translate import (
    plan_to_quarter_rows,
)
from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan

from ..test_ems_runner_power_limit import _coord
from ..test_ems_runner_power_limit import _problem as _runner_problem

_OK = {
    "mode": "active",
    "execution_enabled": True,
    "missing_entities": (),
    "failsafe_available": True,
    "conflicting_feature": False,
}


def _gate(**kw) -> bool:
    return battery_export_plannable(**{**_OK, **kw})


# -- AC-1 / AC-2: the predicate ------------------------------------------------
@pytest.mark.parametrize(
    "refusal",
    [
        {"execution_enabled": False},
        {"missing_entities": ("sensor.x",)},
        {"failsafe_available": False},
        {"conflicting_feature": True},
    ],
)
def test_active_with_a_structural_refusal_is_closed(refusal) -> None:
    assert _gate(**refusal) is False


def test_active_with_everything_clear_is_open() -> None:
    assert _gate() is True


@pytest.mark.parametrize("mode", ["off", "shadow"])
@pytest.mark.parametrize(
    "refusal",
    [
        {"execution_enabled": False},
        {"missing_entities": ("sensor.x",)},
        {"failsafe_available": False},
        {"conflicting_feature": True},
    ],
)
def test_off_and_shadow_are_open_whatever_the_refusal(mode, refusal) -> None:
    assert _gate(mode=mode, **refusal) is True


@pytest.mark.parametrize(
    "unknown",
    [
        {"mode": None},
        {"execution_enabled": None},
        {"missing_entities": None},
        {"failsafe_available": None},
        {"conflicting_feature": None},
    ],
)
def test_unknown_signal_is_open(unknown) -> None:
    assert _gate(**unknown) is True


# -- LP model ------------------------------------------------------------------
def _bat() -> BatterySpec:
    return BatterySpec(
        capacity_kwh=10.0,
        min_soc_frac=0.0,
        max_soc_frac=1.0,
        bands=(EfficiencyBand(5.0, 0.95, 0.95),),
    )


def _full_battery_high_export(**kw) -> Problem:
    base = {
        "steps": 4,
        "step_h": 1.0,
        "import_price": [0.30, 0.30, 0.70, 0.70],
        "export_price": [0.0, 0.0, 0.60, 0.60],
        "load_kwh": [0.0] * 4,
        "pv_kwh": [0.0, 0.0, 0.0, 0.0],
        "battery": _bat(),
        "inverter": InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        "soc0_kwh": 10.0,
        "max_export_kw": 8.0,
    }
    base.update(kw)
    return Problem(**base)


def test_gate_open_still_exports_ac5() -> None:
    plan = solve_plan(_full_battery_high_export())
    assert sum(s.export_kwh for s in plan.steps) > 1.0
    assert _full_battery_high_export().battery_export_blocked is False


def test_gate_closed_plans_no_battery_export_ac4() -> None:
    plan = solve_plan(_full_battery_high_export(battery_export_blocked=True))
    assert all(s.export_kwh <= s.pv_used_kwh + 1e-6 for s in plan.steps)
    assert sum(s.export_kwh for s in plan.steps) == pytest.approx(0.0, abs=1e-6)
    rows = plan_to_quarter_rows(plan, datetime(2027, 1, 5, tzinfo=UTC))
    assert all(r.action in ("hold", "self_consume") for r in rows)


def test_gate_closed_still_allows_pv_surplus_export_ac4() -> None:
    prob = _full_battery_high_export(
        pv_kwh=[0.0, 0.0, 3.0, 3.0], soc0_kwh=10.0, battery_export_blocked=True
    )
    plan = solve_plan(prob)
    assert sum(s.export_kwh for s in plan.steps) > 1.0
    assert all(s.export_kwh <= s.pv_used_kwh + 1e-6 for s in plan.steps)


def test_closed_gate_does_not_flag_export_limit_binding_ac6() -> None:
    plan = solve_plan(_full_battery_high_export(battery_export_blocked=True))
    assert all("export_limit" not in s.binding for s in plan.steps)


def test_gate_closed_leaves_grid_charging_untouched() -> None:
    kw = {
        "import_price": [0.05, 0.05, 0.60, 0.60],
        "export_price": [0.0] * 4,
        "load_kwh": [0.0, 0.0, 2.0, 2.0],
        "soc0_kwh": 0.0,
    }
    on = solve_plan(_full_battery_high_export(**kw))
    off = solve_plan(_full_battery_high_export(battery_export_blocked=True, **kw))
    assert sum(s.import_kwh for s in off.steps) == pytest.approx(
        sum(s.import_kwh for s in on.steps)
    )
    assert sum(s.charge_ac_kwh for s in off.steps) > 1.0


# -- AC-2 / AC-3 / AC-7: the runner builds the problem from the coordinator -----
def test_runner_problem_equals_todays_when_gate_open_or_unknown_ac2() -> None:
    coord = _coord(None)
    _, base = _runner_problem(coord)
    coord.battery_export_plannable = True
    _, opened = _runner_problem(coord)
    assert opened.battery_export_blocked is False
    assert opened == base
    # a coordinator that never set the attribute (no context yet) is open
    del coord.battery_export_plannable
    _, unset = _runner_problem(coord)
    assert unset == base


def test_runner_problem_closed_sets_only_the_field_ac3() -> None:
    coord = _coord(None)
    coord.battery_export_plannable = True
    _, opened = _runner_problem(coord)
    coord.battery_export_plannable = False
    _, closed = _runner_problem(coord)
    assert closed.battery_export_blocked is True
    assert closed.max_export_kw == opened.max_export_kw
    assert closed.block_arbitrage == opened.block_arbitrage
    assert closed.block_arbitrage_steps == opened.block_arbitrage_steps
    assert closed.allow_grid_charging == opened.allow_grid_charging
    assert replace(closed, battery_export_blocked=False) == opened


def test_gate_flip_changes_the_next_problem_ac7() -> None:
    coord = _coord(None)
    seen = []
    for value in (True, False, True):
        coord.battery_export_plannable = value
        seen.append(_runner_problem(coord)[1].battery_export_blocked)
    assert seen == [False, True, False]


# -- AC-8: retrospective runs keep the configured cap ---------------------------
def test_missed_problem_keeps_the_configured_cap_and_ignores_the_gate_ac8() -> None:
    from custom_components.alpha_ems_manager.ems.insight.missed import StepActual
    from custom_components.alpha_ems_manager.ems_insight_inputs import (
        build_missed_problem,
    )

    actuals = [StepActual(datetime(2027, 1, 5, tzinfo=UTC), 0.1, 0.0, 0.3, 0.2)] * 4
    problem = build_missed_problem(
        actuals,
        5.0,
        2.0,
        battery=_bat(),
        inverter=InverterSpec(10.0, False),
        max_export_kw=6.0,
    )
    assert problem.max_export_kw == 6.0
    assert problem.battery_export_blocked is False


def test_contract_rerun_still_exports_under_the_configured_cap_ac8() -> None:
    from custom_components.alpha_ems_manager.ems.comparison.lp_rerun import (
        run_contract_lp,
    )

    result = run_contract_lp(
        [0.30] * 4,
        [0.0, 0.0, 0.60, 0.60],
        [0.0] * 4,
        [0.0] * 4,
        _bat(),
        InverterSpec(10.0, False),
        10.0,
        step_h=1.0,
        max_export_kw=8.0,
    )
    assert any(st.export_kwh > 1.0 for st in result.steps)
