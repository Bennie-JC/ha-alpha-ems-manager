"""Tests for the emergency reserve sizing."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.const import CONF_EMERGENCY_HAS_BACKUP
from custom_components.alpha_ems_manager.ems.emergency_reserve import runtime as rt
from custom_components.alpha_ems_manager.ems.emergency_reserve.sizing import (
    size_reserve,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
    ReserveTargets,
    RiskAssessment,
    RiskLevel,
)

from .test_emergency_reserve_runtime import NOW, ON, _coord, _inputs, _planned, _Source

T0 = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
STARTS = [T0 + timedelta(hours=i) for i in range(12)]
TARGETS = ReserveTargets()


def _assess(level, start=None, end=None, duration=None):
    return RiskAssessment(level, "c", "r", start, end, duration, T0)


def _size(assessment, load=1.0, **over):
    kw = {
        "step_starts": STARTS,
        "load_kwh_per_step": [load] * len(STARTS),
        "capacity_kwh": 10.0,
        "physical_floor_frac": 0.10,
        "max_soc_frac": 0.95,
        "has_backup": True,
        "backup_max_kw": None,
        "critical_load_kw": None,
        "discharge_efficiency": 1.0,
    }
    kw.update(over)
    return size_reserve(assessment, TARGETS, **kw)


def test_no_backup_all_zero():
    out = _size(
        _assess(RiskLevel.ANNOUNCED, T0, T0 + timedelta(hours=5)), has_backup=False
    )
    assert out == (0.0,) * len(STARTS)


def test_small_load_below_target():
    out = _size(_assess(RiskLevel.STORM, T0, T0 + timedelta(hours=2)), load=0.1)
    assert out[0] == out[1] == pytest.approx(0.10 + 0.2 / 10)
    assert out[0] < TARGETS.storm


def test_bounds():
    out = _size(_assess(RiskLevel.ANNOUNCED, T0, T0 + timedelta(hours=10)), load=5.0)
    assert max(out) == pytest.approx(0.95)
    out = _size(_assess(RiskLevel.NORMAL), load=0.0, physical_floor_frac=0.2)
    assert min(out) == pytest.approx(0.2)


def test_window_only_inside():
    start = T0 + timedelta(hours=4)
    out = _size(
        _assess(RiskLevel.ELEVATED, start, start + timedelta(hours=3)), load=2.0
    )
    season = out[0]
    assert season == pytest.approx(0.30)
    assert out[:4] == (season,) * 4
    assert out[4:7] == (0.60,) * 3
    assert out[7:] == (season,) * 5


def test_winter_season_before_window():
    start = T0 + timedelta(hours=4)
    out = _size(
        _assess(RiskLevel.ELEVATED, start, start + timedelta(hours=1)),
        season_level=RiskLevel.WINTER,
    )
    assert out[0] == pytest.approx(0.40)


def test_critical_load_and_backup_caps():
    a = _assess(RiskLevel.ANNOUNCED, T0, T0 + timedelta(hours=4))
    base = _size(a, load=2.0)
    crit = _size(a, load=2.0, critical_load_kw=0.5)
    cap = _size(a, load=2.0, backup_max_kw=0.25)
    assert crit[0] == pytest.approx(0.10 + 0.5 * 4 / 10)
    assert cap[0] == pytest.approx(0.10 + 0.25 * 4 / 10)
    assert cap[0] < crit[0] < base[0]


def test_efficiency_and_beyond_horizon_mean():
    start = T0 + timedelta(hours=10)
    a = _assess(RiskLevel.STORM, start, start + timedelta(hours=4))
    out = _size(a, load=0.5, discharge_efficiency=0.5)
    # 2 h in horizon + 2 h beyond at the mean rate: 4 * 0.5 kWh / 0.5
    assert out[-1] == pytest.approx(0.10 + 4.0 / 10)


def test_open_window_uses_covered_hours():
    out = _size(_assess(RiskLevel.STORM, T0 + timedelta(hours=2)), load=0.5)
    assert out[-1] == pytest.approx(0.10 + 0.5 * 4 / 10)
    assert out[0] == out[1] == min(0.30, 0.10 + 0.2)


@pytest.mark.parametrize(
    "level", [RiskLevel.NORMAL, RiskLevel.ANNOUNCED, RiskLevel.STORM]
)
@pytest.mark.parametrize("physical", [0.0, 0.2])
def test_no_backup_returns_zero_floors_for_every_level(level, physical):
    # Documented contract: without a backup there is no reserve at all and the
    # LP keeps only its physical (protection) floor.
    out = _size(
        _assess(level, T0, T0 + timedelta(hours=5)),
        has_backup=False,
        physical_floor_frac=physical,
    )
    assert out == (0.0,) * len(STARTS)


async def test_no_backup_through_the_runtime_keeps_only_the_physical_floor(
    monkeypatch,
):
    # Real runtime path: an announced outage but no backup -> every floor is 0.0
    # and the problem keeps no emergency floor, so the LP uses min_soc_frac only.
    monkeypatch.setattr(
        rt, "build_sources", lambda hass, options, session: (_Source(_planned()),)
    )
    options = {**ON, CONF_EMERGENCY_HAS_BACKUP: False}
    assert options[CONF_EMERGENCY_HAS_BACKUP] is False
    coord = _coord(options)
    inputs = _inputs(min_soc=20.0)
    out = await rt.EmergencyReserveRuntime().async_prepare(coord, options, NOW, inputs)
    assert set(coord.emergency_reserve.floor_frac_per_step) == {0.0}
    assert out.problem.emergency_floor_frac is None
    assert out.problem.battery.min_soc_frac == pytest.approx(0.2)
