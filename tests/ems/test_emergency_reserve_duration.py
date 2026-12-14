"""Tests for the expected backup duration."""

from __future__ import annotations

from custom_components.alpha_ems_manager.ems.emergency_reserve.duration import (
    backup_hours,
    expected_backup_load_kw,
)

BASE = {
    "soc_frac": 0.6,
    "capacity_kwh": 10.0,
    "physical_floor_frac": 0.1,
    "backup_load_kw": 1.0,
    "discharge_efficiency": 0.9,
    "has_backup": True,
    "backup_max_kw": None,
}


def _hours(**kw):
    return backup_hours(**{**BASE, **kw})


def test_basic_hours():
    assert _hours() == 4.5


def test_none_without_backup():
    assert _hours(has_backup=False) is None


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
