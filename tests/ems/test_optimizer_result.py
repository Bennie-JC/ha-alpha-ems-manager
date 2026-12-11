"""Typed plan result: breakdown, binding constraints, duals, JSON."""

from __future__ import annotations

import json

import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    TerminalValue,
    solve_plan,
)

BAT = BatterySpec(
    capacity_kwh=10.0,
    min_soc_frac=0.0,
    max_soc_frac=1.0,
    bands=(EfficiencyBand(5.0, 0.95, 0.95),),
    wear_eur_per_dc_kwh=0.02,
)
N = 8


def _problem(**kw) -> Problem:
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
    return Problem(**base)


def test_breakdown_sums_to_objective_with_hurdle_and_terminal() -> None:
    terminal = TerminalValue(
        usable_kwh=10.0, slopes_eur_kwh=(0.30, 0.10), breakpoints_kwh=(5.0,)
    )
    plan = solve_plan(_problem(hurdle_eur_kwh=0.02, terminal=terminal))
    assert plan.breakdown.margin_eur > 0
    assert plan.breakdown.total_eur == pytest.approx(plan.objective_eur, abs=1e-6)


def test_full_soc_reports_soc_max() -> None:
    plan = solve_plan(
        _problem(
            soc0_kwh=10.0,
            import_price=[0.1] * N,
            export_price=[0.0] * N,
            pv_kwh=[0.0] * N,
            load_kwh=[0.0] * N,
        )
    )
    assert "soc_max" in plan.steps[0].binding


def test_inverter_limit_reports_ac_limit() -> None:
    plan = solve_plan(
        _problem(
            inverter=InverterSpec(max_ac_kw=1.0, curtail_supported=False),
            pv_kwh=[2.0] * N,
            load_kwh=[0.0] * N,
        )
    )
    assert any("ac_limit" in s.binding for s in plan.steps)


def test_export_limit_binding() -> None:
    plan = solve_plan(
        _problem(
            max_export_kw=1.0,
            import_price=[0.5] * N,
            export_price=[0.2] * N,
            soc0_kwh=10.0,
        )
    )
    assert any("export_limit" in s.binding for s in plan.steps)


def test_stored_energy_value_is_positive_when_later_price_is_high() -> None:
    plan = solve_plan(_problem())
    assert plan.steps[0].stored_energy_value_eur_kwh > 0


def test_end_soc_and_json() -> None:
    plan = solve_plan(_problem())
    assert plan.end_soc_kwh == pytest.approx(plan.steps[-1].soc_kwh)
    d = plan.to_dict()
    assert "raw" not in d
    assert d["end_soc_kwh"] == plan.end_soc_kwh
    json.dumps(d)
