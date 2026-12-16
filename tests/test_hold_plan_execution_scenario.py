"""Scenario: the plan's hold row and the command agree (#2631).

Synthetic values only: SoC a few points above the write floor, house load
1.6 kW, PV 0, an LP ``hold`` row. Either a power-0 hold is written and the plan
row shows ``hold``, or nothing is written and the plan row shows
``self_consume`` with the native discharge. The row comes from the real
``lp_series_rows`` with the coordinator's own execution record.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_POWER,
    NUMBER_DISCHARGE_CUTOFF_SOC,
)
from custom_components.alpha_ems_manager.ems.execution.hold_execution import (
    DECISION_MODEL_SELF_CONSUME,
    DECISION_WRITE_HOLD,
)
from custom_components.alpha_ems_manager.ems_plan_view import (
    LpPlanView,
    iso_utc,
    lp_series_rows,
)

from .test_floor_enforcement_own_mode import _STATES, NOW, _fake
from .test_floor_hold_explicit_row import _row, _tick

HOUSE_LOAD_KW = 1.6
MAX_DISCHARGE_KW = 5.0
STEP_H = 0.25
SOC_ABOVE_FLOOR = 2.0  # points above the write floor
INVERTER_CUTOFF = 12.0


class _Limits:
    def soc_for_energy(self, energy_kwh: float) -> float:
        return 100.0 * energy_kwh / 10.0


def _view() -> LpPlanView:
    """A plan whose first quarter (at NOW) is a hold with the house on the grid."""
    count = 4
    step = SimpleNamespace(
        step=0,
        import_kwh=HOUSE_LOAD_KW * STEP_H,
        export_kwh=0.0,
        charge_ac_kwh=0.0,
        discharge_ac_kwh=0.0,
        pv_used_kwh=0.0,
        grid_charge_kwh=0.0,
        curtailed_kwh=0.0,
        spill_kwh=0.0,
        soc_kwh=3.0,
        stored_energy_value_eur_kwh=0.1,
    )
    return LpPlanView(
        anchor=NOW,
        step_h=STEP_H,
        plan=SimpleNamespace(steps=(step,) * count, simultaneous_steps=()),
        import_price=(0.25,) * count,
        export_price=(0.05,) * count,
        load_kwh=(HOUSE_LOAD_KW * STEP_H,) * count,
        pv_kwh=(0.0,) * count,
        soc0_kwh=3.0,
    )


def _current_row(coord) -> dict:
    rows = lp_series_rows(
        _view(),
        _Limits(),
        hold_execution=coord.hold_execution_record,
        max_discharge_kw=MAX_DISCHARGE_KW,
    )
    return next(row for row in rows if row["start"] == iso_utc(NOW))


def _coordinator_at(hass, reserve, floor):
    coord = _row(hass, reserve, soc=float(floor) + SOC_ABOVE_FLOOR)
    assert coord._read_soc_percent() > reserve.write_floor_percent
    return coord


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_plan_hold_is_executed_as_a_power_zero_hold(
    hass: HomeAssistant, reserve, floor
) -> None:
    fake = _fake(hass)
    fake.inverter_cutoff = INVERTER_CUTOFF
    fake.publish_inverter_cutoff()
    coord = _coordinator_at(hass, reserve, floor)

    assert await _tick(coord, hass) == const.FLOOR_ENFORCE_WRITTEN

    registers = fake.read_back()
    expected = max(float(floor), INVERTER_CUTOFF)
    assert fake.inverter_mode() == "dispatch"
    assert registers[DISPATCH_POWER] == 0.0
    assert registers[DISPATCH_CUTOFF_SOC] == expected
    assert registers[DISPATCH_CUTOFF_SOC] >= reserve.write_floor_percent
    assert fake.writes(NUMBER_DISCHARGE_CUTOFF_SOC) == 0
    assert coord.hold_execution_record.decision == DECISION_WRITE_HOLD
    row = _current_row(coord)
    assert row["action"] == "hold"
    assert row["battery_kw"] == 0.0
    assert row["house_load_kw"] == HOUSE_LOAD_KW and row["pv_kw"] == 0.0


@pytest.mark.parametrize("failure", ["cutoff_pending", "no_readback"])
@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_unexecutable_plan_hold_is_shown_as_self_consume(
    hass: HomeAssistant, reserve, floor, failure
) -> None:
    fake = _fake(hass)
    coord = _coordinator_at(hass, reserve, floor)
    if failure == "cutoff_pending":
        fake.inverter_cutoff = None
        fake.publish_inverter_cutoff()
    else:
        coord._floor_hold_percent = lambda: None
    writes = fake.total_writes

    assert await _tick(coord, hass) == const.FLOOR_ENFORCE_NO_READBACK

    # Nothing is written: no dispatch, no cutoff, no persistent register.
    assert fake.total_writes == writes
    assert fake.inverter_mode() != "dispatch"
    assert fake.writes(NUMBER_DISCHARGE_CUTOFF_SOC) == 0
    assert coord._floor_hold is None
    record = coord.hold_execution_record
    assert record.decision == DECISION_MODEL_SELF_CONSUME
    assert record.reason == const.FLOOR_ENFORCE_NO_READBACK
    row = _current_row(coord)
    assert row["action"] == "self_consume"
    assert row["battery_kw"] == -HOUSE_LOAD_KW
    assert row["battery_kw"] < 0
