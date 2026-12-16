"""Parity of ``natural_quarter`` with the inverter's hold behaviour (invented data)."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.optimizer.natural import natural_quarter

DT = 0.25
ETA = 0.95
STANDBY_KW = 0.04
BAT = BatterySpec(
    capacity_kwh=10.0,
    bands=(EfficiencyBand(5.0, ETA, ETA),),
    standby_kw=STANDBY_KW,
)


def _run(load, pv, soc, floor=2.0, ceiling=10.0):
    r = natural_quarter(
        load_kwh=load,
        pv_kwh=pv,
        soc_kwh=soc,
        floor_kwh=floor,
        ceiling_kwh=ceiling,
        standby_kw=STANDBY_KW,
        step_h=DT,
        charge_segments=BAT.charge_segments(DT),
        discharge_segments=BAT.discharge_segments(DT),
    )
    # AC-4: energy balance and never both directions.
    assert pv + r.import_kwh + r.discharge_ac_kwh == pytest.approx(
        load + r.export_kwh + r.charge_ac_kwh, abs=1e-6
    )
    assert r.charge_ac_kwh == 0.0 or r.discharge_ac_kwh == 0.0
    return r


def test_ac1_soc_above_floor_deficit_is_covered_by_the_battery() -> None:
    r = _run(load=1.0, pv=0.2, soc=5.0)
    assert r.discharge_ac_kwh == pytest.approx(0.8, abs=1e-6)
    assert r.import_kwh == pytest.approx(0.0, abs=1e-6)
    assert r.end_soc_kwh == pytest.approx(5.0 - 0.8 / ETA - 0.01, abs=1e-6)
    assert r.end_soc_kwh == pytest.approx(4.147895, abs=1e-6)


def test_ac1_energy_above_floor_smaller_than_deficit_gives_partial_cover() -> None:
    r = _run(load=1.0, pv=0.2, soc=2.3)
    avail_ac = (2.3 - STANDBY_KW * DT - 2.0) * ETA
    assert 0.0 < avail_ac < 0.8
    assert r.discharge_ac_kwh == pytest.approx(avail_ac, abs=1e-6)
    assert r.import_kwh == pytest.approx(0.8 - avail_ac, abs=1e-6)
    assert r.end_soc_kwh == pytest.approx(2.0, abs=1e-6)


def test_ac2_soc_at_floor_holds_and_grid_covers_the_deficit() -> None:
    r = _run(load=1.0, pv=0.2, soc=2.0)
    assert r.discharge_ac_kwh == 0.0
    assert r.import_kwh == pytest.approx(0.8, abs=1e-6)
    assert r.end_soc_kwh == pytest.approx(2.0, abs=1e-9)


def test_ac3_pv_surplus_charges_the_battery() -> None:
    r = _run(load=0.2, pv=0.7, soc=5.0)
    assert r.charge_ac_kwh == pytest.approx(0.5, abs=1e-6)
    assert r.export_kwh == pytest.approx(0.0, abs=1e-6)
    assert r.import_kwh == 0.0
    assert r.end_soc_kwh == pytest.approx(5.0 + ETA * 0.5 - 0.01, abs=1e-6)
    assert r.end_soc_kwh == pytest.approx(5.465, abs=1e-6)


def test_ac3_ceiling_nearly_reached_exports_the_rest() -> None:
    r = _run(load=0.2, pv=0.7, soc=9.9, ceiling=10.0)
    room_ac = (10.0 - (9.9 - STANDBY_KW * DT)) / ETA
    assert r.charge_ac_kwh == pytest.approx(room_ac, abs=1e-6)
    assert r.export_kwh == pytest.approx(0.5 - room_ac, abs=1e-6)
    assert r.export_kwh > 0.0
    assert r.end_soc_kwh == pytest.approx(10.0, abs=1e-6)


@pytest.mark.parametrize(
    ("floor", "label"),
    [(3.0, "reserve_off"), (3.5, "on_not_raised"), (3.8, "on_raised")],
)
def test_ac5_only_floor_kwh_bounds_the_discharge(floor: float, label: str) -> None:
    policy_floor = 1.0  # lower policy value: must not bound anything
    soc = 4.0
    r = _run(load=1.2, pv=0.0, soc=soc, floor=floor)
    expected = (soc - STANDBY_KW * DT - floor) * ETA
    assert r.discharge_ac_kwh == pytest.approx(expected, abs=1e-6)
    assert r.end_soc_kwh == pytest.approx(floor, abs=1e-6)
    # Bounded by the policy floor instead, the discharge would be larger.
    assert (soc - STANDBY_KW * DT - policy_floor) * ETA > r.discharge_ac_kwh
