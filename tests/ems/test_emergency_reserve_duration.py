"""Tests for the expected backup duration."""

from __future__ import annotations

from custom_components.alpha_ems_manager.ems.emergency_reserve.duration import (
    backup_hours,
    expected_backup_load_kw,
    reserve_hours,
    usable_reserve_hours,
)

BASE = {
    "soc_frac": 0.6,
    "capacity_kwh": 10.0,
    "physical_floor_frac": 0.1,
    "backup_load_kw": 1.0,
    "discharge_efficiency": 0.9,
    "backup_max_kw": None,
}


def _hours(**kw):
    return backup_hours(**{**BASE, **kw})


def test_basic_hours():
    assert _hours() == 4.5


def test_none_for_unknown_or_zero_load():
    assert _hours(backup_load_kw=None) is None
    assert _hours(backup_load_kw=0.0) is None
    assert _hours(backup_load_kw=-1.0) is None


def test_never_negative_at_or_below_floor():
    assert _hours(soc_frac=0.1) == 0.0
    assert _hours(soc_frac=0.05) == 0.0


def test_max_power_caps_load():
    assert _hours(backup_load_kw=5.0, backup_max_kw=2.0) == 2.2
    assert _hours(backup_load_kw=1.0, backup_max_kw=2.0) == 4.5


def test_expected_load_prefers_critical():
    assert expected_backup_load_kw([0.5] * 96, 15, 1.5) == 1.5


def test_expected_load_mean_over_24h():
    # 0.25 kWh per 15 min = 1 kW; steps beyond 24 h are ignored.
    assert expected_backup_load_kw([0.25] * 96 + [100.0] * 10, 15, None) == 1.0


def test_expected_load_unknown():
    assert expected_backup_load_kw([], 15, None) is None
    assert expected_backup_load_kw(None, 15, 0.0) is None


def test_hours_use_discharge_efficiency():
    assert _hours(discharge_efficiency=1.0) == 5.0
    assert _hours(discharge_efficiency=0.5) == 2.5


def test_reserve_hours_ac1_holds_the_reserve_not_the_energy_above_a_floor():
    # AC-1: 9.12 kWh at 0.74 kW is 12.3 h; the old formula fails this.
    assert reserve_hours(9.12, 0.74) == 12.3
    old = backup_hours(
        soc_frac=0.404,
        capacity_kwh=22.8,
        physical_floor_frac=0.40,
        backup_load_kw=0.74,
        discharge_efficiency=1.0,
    )
    assert old != 12.3


def test_reserve_hours_ac2_is_independent_of_soc():
    # The function takes no SoC: the same reserve gives the same hours.
    assert reserve_hours(0.4 * 22.8, 0.74) == reserve_hours(0.4 * 22.8, 0.74) == 12.3


def test_reserve_hours_ac3_none_zero_and_cap():
    assert reserve_hours(9.12, None) is None
    assert reserve_hours(9.12, 0.0) is None
    assert reserve_hours(9.0, 3.0, backup_max_kw=1.5) == 6.0
    assert reserve_hours(9.0, 1.0, backup_max_kw=1.5) == 9.0
    assert (
        usable_reserve_hours(
            reserve_frac=0.4,
            protection_floor_frac=0.1,
            capacity_kwh=10.0,
            discharge_efficiency=1.0,
            backup_load_kw=None,
        )
        is None
    )


def test_usable_reserve_hours_ac4_counts_only_above_protection_floor():
    kw = {
        "protection_floor_frac": 0.1,
        "capacity_kwh": 20.0,
        "discharge_efficiency": 0.9,
        "backup_load_kw": 1.0,
    }
    assert usable_reserve_hours(reserve_frac=0.1, **kw) == 0.0
    assert usable_reserve_hours(reserve_frac=0.4, **kw) == 5.4
    assert usable_reserve_hours(reserve_frac=0.05, **kw) == 0.0
