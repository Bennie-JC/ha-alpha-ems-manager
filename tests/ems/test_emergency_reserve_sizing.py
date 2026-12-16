"""Tests for the emergency reserve sizing."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.emergency_reserve.sizing import (
    size_reserve,
    size_reserve_with_basis,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
    ReserveTargets,
    RiskAssessment,
    RiskLevel,
)

T0 = datetime(2027, 10, 5, 0, 0, tzinfo=UTC)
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
        "backup_max_kw": None,
        "critical_load_kw": None,
        "discharge_efficiency": 1.0,
    }
    kw.update(over)
    return size_reserve(assessment, TARGETS, **kw)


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


def _basis(assessment, load=1.0, targets=TARGETS, **over):
    kw = {
        "step_starts": STARTS,
        "load_kwh_per_step": [load] * len(STARTS),
        "capacity_kwh": 10.0,
        "physical_floor_frac": 0.10,
        "max_soc_frac": 0.95,
        "backup_max_kw": None,
        "critical_load_kw": None,
        "discharge_efficiency": 1.0,
    }
    kw.update(over)
    return size_reserve_with_basis(assessment, targets, **kw)


def test_basis_target_when_target_is_below_the_load_need():
    floors, basis = _basis(_assess(RiskLevel.NORMAL), load=5.0)
    assert basis == "target"
    assert floors[0] == pytest.approx(TARGETS.normal)


def test_basis_load_when_the_load_need_is_below_the_target():
    floors, basis = _basis(_assess(RiskLevel.NORMAL), load=0.1)
    assert basis == "load"
    assert floors[0] == pytest.approx(0.10 + 0.4 / 10)


def test_basis_tie_counts_as_target():
    # needed = 0.10 + 4 * load / 10 = 0.30 with load 0.5
    _, basis = _basis(_assess(RiskLevel.NORMAL), load=0.5, discharge_efficiency=1.0)
    assert basis == "target"


def test_basis_floor_wins_over_load():
    floors, basis = _basis(_assess(RiskLevel.NORMAL), load=0.0, physical_floor_frac=0.5)
    assert basis == "floor"
    assert floors[0] == pytest.approx(0.5)


def test_basis_floor_wins_over_a_target_below_the_floor():
    floors, basis = _basis(
        _assess(RiskLevel.NORMAL), load=5.0, targets=ReserveTargets(normal=0.0)
    )
    assert basis == "floor"
    assert floors[0] == pytest.approx(0.10)


def test_basis_cap_wins_over_target():
    floors, basis = _basis(
        _assess(RiskLevel.NORMAL),
        load=5.0,
        targets=ReserveTargets(normal=0.99),
        max_soc_frac=0.80,
    )
    assert basis == "cap"
    assert floors[0] == pytest.approx(0.80)


def test_basis_of_step_zero_follows_window_or_season():
    inside = _assess(RiskLevel.STORM, T0, T0 + timedelta(hours=2))
    floors, basis = _basis(inside, load=5.0)
    assert basis == "target" and floors[0] == pytest.approx(TARGETS.storm)
    start = T0 + timedelta(hours=4)
    outside = _assess(RiskLevel.STORM, start, start + timedelta(hours=2))
    floors, basis = _basis(outside, load=0.1)
    assert basis == "load" and floors[0] < TARGETS.normal
    # Low load before the window, high load inside: only the window hits target.
    loads = [0.1] * 4 + [5.0] * 8
    floors, basis = _basis(outside, load_kwh_per_step=loads)
    assert basis == "load" and floors[5] == pytest.approx(TARGETS.storm)
    floors, basis = _basis(
        _assess(RiskLevel.STORM, T0, T0 + timedelta(hours=2)), load_kwh_per_step=loads
    )
    assert basis == "load"


def test_basis_is_none_without_steps_and_size_reserve_matches():
    assert _basis(_assess(RiskLevel.NORMAL), step_starts=[], load_kwh_per_step=[]) == (
        (),
        None,
    )
    a = _assess(RiskLevel.STORM, T0, T0 + timedelta(hours=2))
    assert _size(a, load=0.3) == _basis(a, load=0.3)[0]


NORMAL_WINTER = [RiskLevel.NORMAL] * 6 + [RiskLevel.WINTER] * 6


def test_scalar_season_level_is_unchanged_by_the_sequence_support():
    start = T0 + timedelta(hours=4)
    a = _assess(RiskLevel.ELEVATED, start, start + timedelta(hours=3))
    assert _size(a, season_level=RiskLevel.WINTER) == _size(
        a, season_level=[RiskLevel.WINTER] * len(STARTS)
    )


def test_sequence_season_sizes_each_step_with_its_own_season():
    out = _size(_assess(RiskLevel.NORMAL), season_level=NORMAL_WINTER)
    assert out[:6] == (pytest.approx(0.30),) * 6
    assert out[6:] == (pytest.approx(0.40),) * 6


def test_sequence_season_outside_window_applies_the_step_season():
    start = T0 + timedelta(hours=4)
    a = _assess(RiskLevel.ELEVATED, start, start + timedelta(hours=3))
    out = _size(a, load=2.0, season_level=NORMAL_WINTER)
    assert out[0] == pytest.approx(0.30)
    assert out[4] == pytest.approx(0.60)
    assert out[7] == pytest.approx(0.40)
    assert out[10] == pytest.approx(0.40)


def test_sequence_season_above_the_assessed_level_wins_inside_the_window():
    targets = ReserveTargets(winter=0.7, elevated=0.5)
    a = _assess(RiskLevel.ELEVATED, T0, T0 + timedelta(hours=12))
    out = size_reserve(
        a,
        targets,
        step_starts=STARTS,
        load_kwh_per_step=[2.0] * 12,
        capacity_kwh=10.0,
        physical_floor_frac=0.10,
        max_soc_frac=0.95,
        backup_max_kw=None,
        critical_load_kw=None,
        discharge_efficiency=1.0,
        season_level=NORMAL_WINTER,
    )
    assert out[:6] == (pytest.approx(0.5),) * 6
    assert out[6:] == (pytest.approx(0.7),) * 6


@pytest.mark.parametrize("assessed", [RiskLevel.ELEVATED, RiskLevel.STORM])
@pytest.mark.parametrize("season", [RiskLevel.NORMAL, RiskLevel.WINTER])
def test_warning_or_outage_window_combines_with_the_step_season_as_max(
    assessed, season
):
    a = _assess(assessed, T0, T0 + timedelta(hours=12))
    out = _size(a, load=2.0, season_level=[season] * 12)
    expected = max(
        _size(a, load=2.0, season_level=season)[0],
        _size(_assess(season), load=2.0)[0],
    )
    assert out == (pytest.approx(expected),) * 12


def test_sequence_season_must_match_the_steps():
    with pytest.raises(ValueError, match="must match"):
        _size(_assess(RiskLevel.NORMAL), season_level=[RiskLevel.NORMAL])
