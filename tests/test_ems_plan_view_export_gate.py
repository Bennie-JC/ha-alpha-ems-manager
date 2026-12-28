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


# --- battery vs net labelling (#4498): additive only ----------------------


def test_series_quantities_name_the_five_power_series() -> None:
    from custom_components.alpha_ems_manager.ems_plan_view import (
        LP_SERIES_QUANTITIES,
    )

    assert {k: v["quantity"] for k, v in LP_SERIES_QUANTITIES.items()} == {
        "battery_kw": "battery_ac_power",
        "pv_kw": "pv_power",
        "house_load_kw": "house_load",
        "import_kw": "net_grid_import",
        "export_kw": "net_grid_export",
    }
    assert all(v["unit"] == "kW" for v in LP_SERIES_QUANTITIES.values())
    # The series keys and row values stay as they were: only a table is added.
    rows = _rows()
    assert all(set(LP_SERIES_QUANTITIES) <= set(r) for r in rows)
    assert all(set(LP_SERIES_KEYS) == set(r) for r in rows)


def test_plan_sensor_publishes_series_quantities() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import sensor
    from custom_components.alpha_ems_manager.ems_plan_view import (
        LP_SERIES_QUANTITIES,
    )

    coordinator = SimpleNamespace()
    patches = {
        "_lp_series": lambda c: [],
        "_plan_reserve_pct": lambda c: None,
        "_not_executed_today": lambda c: None,
        "_plan_vs_executed": lambda c: None,
        "_plan_meta": lambda c: {},
        "_display_only_meta": lambda c: {},
    }
    coordinator.display_plan_view = lambda: None
    originals = {k: getattr(sensor, k) for k in patches}
    try:
        for k, v in patches.items():
            setattr(sensor, k, v)
        attrs = sensor._lp_plan_series_attributes(coordinator)
    finally:
        for k, v in originals.items():
            setattr(sensor, k, v)
    assert attrs["series_quantities"] == LP_SERIES_QUANTITIES
    assert attrs["battery_kw_sign"] == "positive = charging, negative = discharging"


def test_export_and_charge_targets_state_their_basis_and_keep_old_keys() -> None:
    from datetime import timedelta

    from custom_components.alpha_ems_manager import ems_runner
    from custom_components.alpha_ems_manager.ems.execution.translate import RowSpec

    def block(action: str) -> list[RowSpec]:
        out = []
        for i in range(4):
            start = NOW + timedelta(minutes=15 * i)
            out.append(
                RowSpec(
                    start=start,
                    end=start + timedelta(minutes=15),
                    action=action,
                    battery_kwh=0.5,
                    grid_authorised_kwh=0.5 if action == "charge" else 0.0,
                    grid_export_target_kwh=0.25 if action == "export" else 0.0,
                    grid_export_caused_kwh=0.0,
                    desired_grid_kw=0.4,
                )
            )
        return out

    export = ems_runner.lp_export_target(block("export"), NOW, 0.0)
    assert export["battery_target_basis"] == "battery_ac_discharge_energy"
    assert export["grid_target_basis"] == "net_meter_export_energy"
    # Golden: the pre-existing keys keep their values; battery and net differ.
    assert export["battery_target_kwh"] == 2.0
    assert export["grid_target_kwh"] == 1.0
    assert export["average_power_kw"] == 2.0
    assert export["first_power_kw"] == 2.0
    assert export["charge_source"] is None
    assert export["intent"] == "net_export"
    charge = ems_runner.lp_target(block("charge"), NOW, 0.0)
    assert charge["battery_target_basis"] == "battery_ac_charge_energy"
    assert charge["grid_target_basis"] == "net_meter_import_energy"
    assert charge["battery_target_kwh"] == 2.0
    assert charge["grid_target_kwh"] is None
    assert charge["charge_source"] == "grid"
