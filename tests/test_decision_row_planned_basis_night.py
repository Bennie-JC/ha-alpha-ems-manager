"""Schema 6 keeps the five old planned/executed fields on a feasible night."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.insight import decision_row as dr

NIGHT_START = datetime(2026, 3, 1, 22, 0, tzinfo=UTC)
PLANNED = [1.0, 1.0, 1.0, 1.0, 0.0, -0.5, -0.5, -0.5, -0.5]
MEASURED = [0.9, 1.1, 0.8, 1.0, 0.0, -0.4, -0.5, -0.6, None]


def _cell(value):
    return {"value": value, "label": "measured"}


def _night_section():
    quarters = {}
    soc = 30.0
    for i, (planned, measured) in enumerate(zip(PLANNED, MEASURED, strict=True)):
        slot = NIGHT_START + timedelta(minutes=15 * i)
        quarters[slot.strftime("%H:%M")] = {
            "quarter_start": slot.isoformat(),
            "planned_battery_kwh": _cell(planned),
            "measured_battery_kwh": _cell(measured)
            if measured is not None
            else {"label": "not computed", "reason": "no_samples"},
            "execution_gap": "not_executed" if i == 3 else None,
            "soc_start_pct": soc,
        }
        soc += planned * 10.0  # 10 kWh battery: 10 % per kWh
    return {"execution": {"quarters": quarters}}


def _previous_builder(section):
    """The old sums: sign-split ``_kwh`` over every quarter's planned/measured cell."""
    quarters = list(section["execution"]["quarters"].values())
    planned = [q["planned_battery_kwh"]["value"] for q in quarters]
    measured = [
        q["measured_battery_kwh"]["value"]
        for q in quarters
        if "value" in q["measured_battery_kwh"]
    ]
    return {
        "planned_charge_kwh": dr._kwh(planned, charge=True),
        "planned_discharge_kwh": dr._kwh(planned, charge=False),
        "executed_charge_kwh": dr._kwh(measured, charge=True),
        "executed_discharge_kwh": dr._kwh(measured, charge=False),
        "deviation_quarters": sum(1 for q in quarters if q["execution_gap"]),
    }


def test_feasible_night_keeps_the_five_old_fields_with_and_without_a_spec() -> None:
    section = _night_section()
    expected = _previous_builder(section)
    spec = BatterySpec(
        capacity_kwh=10.0,
        min_soc_frac=0.10,
        max_soc_frac=0.95,
        bands=(EfficiencyBand(5.0, 0.9, 0.9),),
    )
    for external in ({"battery_spec": spec}, {}):
        row = dr.build_decision_row("2026-03-02", section, None, external)
        assert {k: row[k] for k in expected} == expected
    row = dr.build_decision_row("2026-03-02", section, None, {"battery_spec": spec})
    assert row["planned_over_feasible"] is False
    assert row["planned_charge_raw_kwh"] == row["planned_charge_kwh"] == 4.0
