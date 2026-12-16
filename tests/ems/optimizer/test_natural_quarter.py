"""Parity of ``natural_quarter`` with the inverter's hold behaviour (invented data)."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.optimizer.natural import natural_quarter

DT = 0.25
BAT = BatterySpec(
    capacity_kwh=10.0,
    min_soc_frac=0.3,
    max_soc_frac=0.9,
    bands=(EfficiencyBand(2.0, 0.95, 0.95), EfficiencyBand(5.0, 0.90, 0.90)),
    standby_kw=0.04,
)
FLOOR = 3.0
CEIL = 9.0


def _run(load: float, pv: float, soc: float):
    return natural_quarter(
        load_kwh=load,
        pv_kwh=pv,
        soc_kwh=soc,
        floor_kwh=FLOOR,
        ceiling_kwh=CEIL,
        standby_kw=BAT.standby_kw,
        step_h=DT,
        charge_segments=BAT.charge_segments(DT),
        discharge_segments=BAT.discharge_segments(DT),
    )


def test_soc_above_reserve_discharges_the_deficit() -> None:
    r = _run(load=0.3, pv=0.0, soc=6.0)
    assert r.discharge_ac_kwh == pytest.approx(0.3)
    assert r.import_kwh == pytest.approx(0.0)
    assert r.charge_ac_kwh == 0.0 and r.export_kwh == 0.0
    assert r.end_soc_kwh == pytest.approx(6.0 - 0.04 * DT - 0.3 / 0.95)


def test_soc_at_reserve_holds_and_grid_covers_the_rest() -> None:
    r = _run(load=0.3, pv=0.1, soc=FLOOR)
    assert r.discharge_ac_kwh == 0.0
    assert r.import_kwh == pytest.approx(0.2)
    # Only the standby loss moves the SoC; it never discharges below the floor.
    assert r.end_soc_kwh == pytest.approx(FLOOR - 0.04 * DT)


def test_discharge_is_bounded_by_energy_above_the_floor() -> None:
    r = _run(load=1.0, pv=0.0, soc=FLOOR + 0.2)
    assert r.end_soc_kwh == pytest.approx(FLOOR)
    assert 0.0 < r.discharge_ac_kwh < 1.0
    assert r.import_kwh == pytest.approx(1.0 - r.discharge_ac_kwh)


def test_pv_surplus_charges_then_exports() -> None:
    r = _run(load=0.1, pv=0.6, soc=6.0)
    assert r.charge_ac_kwh == pytest.approx(0.5)
    assert r.export_kwh == pytest.approx(0.0)
    assert r.end_soc_kwh > 6.0 - 0.04 * DT
    full = _run(load=0.1, pv=0.6, soc=CEIL)
    assert full.charge_ac_kwh < 0.5  # standby frees only a sliver of room
    assert full.export_kwh == pytest.approx(0.5 - full.charge_ac_kwh)
    assert full.end_soc_kwh <= CEIL + 1e-9
