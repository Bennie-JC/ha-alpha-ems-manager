"""Gate-closed LP output through the plan-series consumer (#2416). Synthetic."""

from __future__ import annotations

from datetime import UTC, datetime

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan
from custom_components.alpha_ems_manager.ems_plan_view import (
    LP_SERIES_KEYS,
    build_plan_view,
    lp_series_rows,
)

NOW = datetime(2030, 1, 10, 0, 0, tzinfo=UTC)


class _Limits:
    def soc_for_energy(self, energy_kwh: float) -> float:
        return 10.0 * energy_kwh


def _problem(**kw) -> Problem:
    base = {
        "steps": 4,
        "step_h": 1.0,
        "import_price": [0.30, 0.30, 0.70, 0.70],
        "export_price": [0.0, 0.0, 0.60, 0.60],
        "load_kwh": [0.0, 1.0, 0.0, 0.0],
        "pv_kwh": [0.0] * 4,
        "battery": BatterySpec(
            capacity_kwh=10.0,
            min_soc_frac=0.0,
            max_soc_frac=1.0,
            bands=(EfficiencyBand(5.0, 0.95, 0.95),),
        ),
        "inverter": InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        "soc0_kwh": 10.0,
        "max_export_kw": 8.0,
    }
    base.update(kw)
    return Problem(**base)


def _rows(**kw):
    problem = _problem(**kw)
    view = build_plan_view(solve_plan(problem), problem, NOW)
    return lp_series_rows(view, _Limits())


def test_gate_closed_series_has_no_export_block() -> None:
    rows = _rows(battery_export_blocked=True)
    assert len(rows) == 4
    assert all(set(LP_SERIES_KEYS) <= set(r) for r in rows)
    assert all(r["export_kw"] == 0.0 for r in rows)
    assert all(r["action"] != "export" for r in rows)


def test_gate_open_series_still_has_export_rows() -> None:
    rows = _rows()
    assert any(r["action"] == "export" for r in rows)


def test_self_consume_keeps_negative_battery_kw_as_discharge_into_the_house() -> None:
    rows = _rows(battery_export_blocked=True)
    house = rows[1]
    assert house["action"] == "self_consume"
    assert house["battery_kw"] < 0
