"""Window energy helper: capped planned versus measured battery kWh."""

from datetime import datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.insight.window_energy import (
    QuarterEnergy,
    window_energy,
)

T0 = datetime(2026, 1, 1, 0, 0)


def spec(eta=0.9):
    return BatterySpec(
        capacity_kwh=10.0,
        min_soc_frac=0.10,
        max_soc_frac=0.95,
        bands=(EfficiencyBand(5.0, eta, eta),),
    )


def q(i, planned, measured=None, soc=None, end=None):
    return QuarterEnergy(T0 + timedelta(minutes=15 * i), planned, measured, soc, end)


def infeasible():
    return [q(i, -2.0, None, 30.0 if i == 0 else None) for i in range(4)]


def cycle():
    return [
        q(0, -3.0, -3.2, 50.0, 16.7),
        q(1, 3.0, 2.6, 16.7, 43.7),
        q(2, 3.0, 2.6, 43.7, 70.7),
        q(3, -3.0, -3.2, 70.7, 37.4),
    ]


def test_ac1_single_swing_infeasible():
    d = window_energy(infeasible(), spec())["discharge"]
    assert d["planned_raw_kwh"] == pytest.approx(8.0)
    assert d["feasible_max_kwh"] == pytest.approx(1.8)
    assert d["planned_capped_kwh"] == pytest.approx(1.8)
    assert d["cap_applied"] is True
    assert d["over_feasible"] is True
    assert d["quarters"] == 4


def test_ac2_ac3_multi_cycle_not_capped_and_directions_separate():
    r = window_energy(cycle(), spec())
    for key in ("charge", "discharge"):
        assert r[key]["planned_raw_kwh"] == pytest.approx(6.0)
        assert r[key]["planned_capped_kwh"] == pytest.approx(6.0)
        assert r[key]["cap_applied"] is False
        assert r[key]["over_feasible"] is False
    assert r["discharge"]["measured_kwh"] == pytest.approx(6.4)
    assert r["charge"]["measured_kwh"] == pytest.approx(5.2)
    assert r["charge"]["quarters"] == 2 and r["discharge"]["quarters"] == 2


def test_ac4_bases_and_eta_conversion():
    r = window_energy(infeasible(), spec(0.8))
    assert r["planned_basis"] == "battery_ac"
    assert r["measured_basis"] == "battery_dc"
    assert r["discharge"]["feasible_max_kwh"] == pytest.approx(1.6)
    rows = [q(0, -2.0, -1.5, 30.0), q(1, -2.0, -1.5)]
    assert window_energy(rows, spec(0.8))["discharge"]["measured_kwh"] == 3.0


def test_charge_cap_converted_with_eta():
    rows = [q(i, 2.0, 1.0, 90.0 if i == 0 else None) for i in range(3)]
    c = window_energy(rows, spec(0.8))["charge"]
    assert c["feasible_max_kwh"] == pytest.approx(0.05 * 10 / 0.8)
    assert c["planned_capped_kwh"] == pytest.approx(0.625)
    assert c["measured_kwh"] == pytest.approx(3.0)


def test_ac5_unknown_soc_segment():
    rows = [
        q(0, -1.0, None, None),
        q(1, -1.0),
        q(2, 0.0),
        *[q(3 + i, -2.0, None, 30.0 if i == 0 else None) for i in range(4)],
    ]
    d = window_energy(rows, spec())["discharge"]
    assert d["cap_unknown"] is True
    assert d["cap_applied"] is None and d["over_feasible"] is None
    assert d["planned_raw_kwh"] == pytest.approx(10.0)
    assert d["planned_capped_kwh"] == pytest.approx(2.0 + 1.8)


def test_ac6_gap_starts_new_segment():
    rows = [q(0, -1.0, None, 30.0), q(1, -1.0), q(3, -1.0, None, 30.0), q(4, -1.0)]
    d = window_energy(rows, spec())["discharge"]
    assert d["feasible_max_kwh"] == pytest.approx(3.6)
    assert d["planned_capped_kwh"] == pytest.approx(3.6)
    contiguous = [q(i, -1.0, None, 30.0 if i == 0 else None) for i in range(4)]
    assert window_energy(contiguous, spec())["discharge"]["feasible_max_kwh"] == (
        pytest.approx(1.8)
    )


def test_ac7_empty_and_all_none():
    for rows in ([], [QuarterEnergy(None, None, None, None, None)]):
        r = window_energy(rows, spec())
        for key in ("charge", "discharge"):
            assert r[key]["planned_raw_kwh"] == 0.0
            assert r[key]["planned_capped_kwh"] == 0.0
            assert r[key]["measured_kwh"] == 0.0
            assert r[key]["over_feasible"] is None


def test_floor_headroom_below_zero_counts_as_zero():
    rows = [q(0, -1.0, None, 5.0), q(1, -1.0)]
    d = window_energy(rows, spec())["discharge"]
    assert d["feasible_max_kwh"] == 0.0 and d["planned_capped_kwh"] == 0.0
    assert d["cap_applied"] is True
