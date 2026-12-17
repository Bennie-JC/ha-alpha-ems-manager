"""Tests for the emergency reserve sizing."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.emergency_reserve.risk import (
    season_levels_per_step,
)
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


def _size(assessment, load=0.0, targets=TARGETS, **over):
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
    return size_reserve(assessment, targets, **kw)


def test_small_load_below_target():
    out = _size(_assess(RiskLevel.STORM, T0, T0 + timedelta(hours=2)), load=0.1)
    assert out[0] == out[1] == pytest.approx(TARGETS.storm)


def test_bounds():
    out = _size(_assess(RiskLevel.ANNOUNCED, T0, T0 + timedelta(hours=10)), load=5.0)
    assert max(out) == pytest.approx(0.95)
    out = _size(_assess(RiskLevel.NORMAL), load=0.0, physical_floor_frac=0.5)
    assert min(out) == pytest.approx(0.5)


def test_window_only_inside():
    start = T0 + timedelta(hours=4)
    out = _size(
        _assess(RiskLevel.ELEVATED, start, start + timedelta(hours=3)), load=0.0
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
    low = ReserveTargets(announced=0.0, normal=0.0)  # the load decides here
    base = _size(a, load=2.0, targets=low)
    crit = _size(a, load=2.0, targets=low, critical_load_kw=0.5)
    cap = _size(a, load=2.0, targets=low, backup_max_kw=0.25)
    assert crit[0] == pytest.approx(0.10 + 0.5 * 4 / 10)
    assert cap[0] == pytest.approx(0.10 + 0.25 * 4 / 10)
    assert cap[0] < crit[0] < base[0]


def test_efficiency_and_beyond_horizon_mean():
    start = T0 + timedelta(hours=10)
    a = _assess(RiskLevel.STORM, start, start + timedelta(hours=4))
    out = _size(
        a, load=0.5, discharge_efficiency=0.5, targets=ReserveTargets(storm=0.1)
    )
    # 2 h in horizon + 2 h beyond at the mean rate: 4 * 0.5 kWh / 0.5
    assert out[-1] == pytest.approx(0.10 + 4.0 / 10)


def test_open_window_uses_covered_hours():
    out = _size(
        _assess(RiskLevel.STORM, T0 + timedelta(hours=2)),
        load=0.5,
        targets=ReserveTargets(normal=0.0, storm=0.1),
    )
    assert out[-1] == pytest.approx(0.10 + 0.5 * 4 / 10)
    # The season before the window: the load need of the covered hours.
    assert out[0] == out[1] == pytest.approx(0.10 + 0.5 * 4 / 10)


def _basis(assessment, load=0.0, targets=TARGETS, **over):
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


def test_basis_load_clamped_to_max_soc_is_cap():
    floors, basis = _basis(_assess(RiskLevel.NORMAL), load=5.0)
    assert basis == "cap"
    assert floors[0] == pytest.approx(0.95)


def test_basis_target_when_the_load_need_is_below_the_target():
    floors, basis = _basis(_assess(RiskLevel.NORMAL), load=0.1)
    assert basis == "target"
    assert floors[0] == pytest.approx(TARGETS.normal)


def test_basis_load_when_the_load_needs_more_than_the_target():
    floors, basis = _basis(_assess(RiskLevel.NORMAL), load=1.5)
    assert basis == "load"
    assert floors[0] == pytest.approx(0.10 + 1.5 * 4 / 10)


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
        _assess(RiskLevel.NORMAL), load=0.0, targets=ReserveTargets(normal=0.0)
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
    floors, basis = _basis(inside, load=0.1)
    assert basis == "target" and floors[0] == pytest.approx(TARGETS.storm)
    start = T0 + timedelta(hours=4)
    outside = _assess(RiskLevel.STORM, start, start + timedelta(hours=2))
    floors, basis = _basis(outside, load=0.1)
    assert basis == "target" and floors[0] == pytest.approx(TARGETS.normal)
    # Low load before the window, high load inside: the load raises the window
    # above the target (clamped to the maximum SoC); step zero stays the season.
    loads = [0.1] * 4 + [5.0] * 8
    floors, basis = _basis(outside, load_kwh_per_step=loads)
    assert basis == "target" and floors[5] == pytest.approx(0.95)
    floors, basis = _basis(
        _assess(RiskLevel.STORM, T0, T0 + timedelta(hours=2)), load_kwh_per_step=loads
    )
    assert basis == "target" and floors[0] == pytest.approx(TARGETS.storm)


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
    out = _size(a, load=0.0, season_level=NORMAL_WINTER)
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
        load_kwh_per_step=[0.0] * 12,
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


# -- level matrix, window edges and floor guarantees (issue #2619) -------------

LEVEL_PERCENT = [
    (RiskLevel.NORMAL, 30),
    (RiskLevel.WINTER, 40),
    (RiskLevel.ELEVATED, 60),
    (RiskLevel.STORM, 80),
    (RiskLevel.ANNOUNCED, 100),
]
BIG_LOAD = 0.0  # low expected load: the level target decides


def _level_assessment(level: RiskLevel) -> RiskAssessment:
    """Return an assessment of ``level`` whose window covers the whole horizon."""
    if level in (RiskLevel.NORMAL, RiskLevel.WINTER):
        return _assess(level)
    return _assess(level, T0, T0 + timedelta(hours=12))


@pytest.mark.parametrize(("level", "percent"), LEVEL_PERCENT)
def test_each_default_level_maps_to_its_percentage(level, percent):
    out = _size(
        _level_assessment(level),
        load=BIG_LOAD,
        max_soc_frac=1.0,
        season_level=level if level <= RiskLevel.WINTER else RiskLevel.NORMAL,
    )
    assert out == pytest.approx((percent / 100.0,) * len(STARTS))


def _floor_case(case: str):
    """Return (assessment, season) of reserve off, on-not-raised, on-raised."""
    if case == "off":
        return _assess(RiskLevel.NORMAL), RiskLevel.NORMAL, False
    if case == "on_not_raised":
        return _assess(RiskLevel.NORMAL), RiskLevel.NORMAL, True
    return _level_assessment(RiskLevel.ANNOUNCED), RiskLevel.NORMAL, True


FLOOR_CASES = ["off", "on_not_raised", "on_raised"]


@pytest.mark.parametrize("case", FLOOR_CASES)
@pytest.mark.parametrize("level", list(RiskLevel))
def test_step_floor_is_never_below_the_physical_floor_for_any_level(case, level):
    assessment, season, reserve_on = _floor_case(case)
    if case == "on_raised":
        assessment = _level_assessment(level)
    targets = TARGETS if reserve_on else ReserveTargets(0, 0, 0, 0, 0)
    out = size_reserve(
        assessment,
        targets,
        step_starts=STARTS,
        load_kwh_per_step=[BIG_LOAD] * len(STARTS),
        capacity_kwh=10.0,
        physical_floor_frac=0.10,
        max_soc_frac=0.95,
        backup_max_kw=None,
        critical_load_kw=None,
        discharge_efficiency=1.0,
        season_level=season,
    )
    assert min(out) >= 0.10
    assert min(out) > 0.0
    if not reserve_on:
        assert out == pytest.approx((0.10,) * len(STARTS))


def _edge_steps(first: datetime, hours: int = 6) -> list[datetime]:
    return [first + timedelta(hours=h) for h in range(hours)]


@pytest.mark.parametrize(
    ("first", "expected"),
    [
        # Into winter at 1 December and out of it at 1 March (mild forecast).
        (datetime(2026, 11, 30, 22, tzinfo=UTC), (0.30,) * 2 + (0.40,) * 4),
        (datetime(2027, 2, 28, 22, tzinfo=UTC), (0.40,) * 2 + (0.30,) * 4),
        # Whole days: last day of February winter, 1 March normal.
        (datetime(2027, 2, 28, 0, tzinfo=UTC), (0.40,) * 6),
        (datetime(2027, 3, 1, 0, tzinfo=UTC), (0.30,) * 6),
        (datetime(2026, 11, 30, 0, tzinfo=UTC), (0.30,) * 6),
        (datetime(2026, 12, 1, 0, tzinfo=UTC), (0.40,) * 6),
    ],
)
@pytest.mark.parametrize("case", FLOOR_CASES)
def test_step_floor_switches_at_the_window_edge_crossing_midnight(
    case, first, expected
):
    steps = _edge_steps(first)
    levels, _ = season_levels_per_step(
        steps, [(first + timedelta(hours=h), 9.0) for h in range(72)]
    )
    assessment, _season, reserve_on = _floor_case(case)
    if case == "on_raised":
        # An announced window over the whole edge horizon.
        assessment = _assess(
            RiskLevel.ANNOUNCED, first, first + timedelta(hours=len(steps))
        )
    out = size_reserve(
        assessment,
        TARGETS if reserve_on else ReserveTargets(0, 0, 0, 0, 0),
        step_starts=steps,
        load_kwh_per_step=[BIG_LOAD] * len(steps),
        capacity_kwh=10.0,
        physical_floor_frac=0.10,
        max_soc_frac=0.95,
        backup_max_kw=None,
        critical_load_kw=None,
        discharge_efficiency=1.0,
        season_level=levels,
    )
    if not reserve_on:
        # Off: no reserve target, so the season edge changes nothing.
        assert out == pytest.approx((0.10,) * len(steps))
    elif case == "on_not_raised":
        assert out == pytest.approx(expected)
    else:
        # Raised: the announced window covers the horizon and the higher floor
        # wins over the season floor on both sides of the edge.
        assert out == pytest.approx((0.95,) * len(steps))
        assert all(o >= e for o, e in zip(out, expected, strict=True))


_LEVELS = [
    (RiskLevel.NORMAL, "normal"),
    (RiskLevel.WINTER, "winter"),
    (RiskLevel.ELEVATED, "elevated"),
    (RiskLevel.STORM, "storm"),
    (RiskLevel.ANNOUNCED, "announced"),
]


@pytest.mark.parametrize(("level", "name"), _LEVELS)
def test_low_load_gives_the_level_target(level, name):
    floors, basis = _basis(_assess(level), load=0.01, max_soc_frac=1.0)
    assert basis == "target"
    assert floors[0] == pytest.approx(getattr(TARGETS, name))


@pytest.mark.parametrize(("level", "name"), _LEVELS)
def test_risk_window_low_load_gives_the_level_target(level, name):
    a = _assess(level, T0, T0 + timedelta(hours=3))
    floors, basis = _basis(a, load=0.01, max_soc_frac=1.0)
    assert floors[0] == pytest.approx(getattr(TARGETS, name))
    assert basis == "target"


def test_load_above_the_target_raises_it():
    floors, basis = _basis(_assess(RiskLevel.WINTER), load=1.5)
    assert basis == "load"
    assert floors[0] == pytest.approx(0.10 + 1.5 * 4 / 10)
    assert floors[0] > TARGETS.winter


def test_default_off_low_load_gives_the_level_target():
    # Needs 8 % above the 10 % floor; winter target is 40 %.
    floors, basis = _basis(_assess(RiskLevel.WINTER), load=0.2)
    assert floors[0] == pytest.approx(TARGETS.winter)
    assert basis == "target"


def test_allow_load_below_target_uses_the_load_need():
    floors, basis = _basis(
        _assess(RiskLevel.WINTER), load=0.2, allow_load_below_target=True
    )
    assert floors[0] == pytest.approx(0.18)
    assert basis == "load"


def test_allow_load_below_target_keeps_the_target_when_load_needs_more():
    floors, basis = _basis(
        _assess(RiskLevel.WINTER), load=1.5, allow_load_below_target=True
    )
    assert floors[0] == pytest.approx(TARGETS.winter)
    assert basis == "target"


@pytest.mark.parametrize("load", [0.0, 0.05, 0.5, 3.0])
@pytest.mark.parametrize("floor", [0.05, 0.10, 0.5])
def test_allow_load_below_target_never_below_the_physical_floor(load, floor):
    a = _assess(RiskLevel.STORM, T0, T0 + timedelta(hours=3))
    out, _ = _basis(
        a, load=load, physical_floor_frac=floor, allow_load_below_target=True
    )
    assert min(out) >= floor


def test_custom_option_value_is_respected():
    floors, basis = _basis(
        _assess(RiskLevel.WINTER), load=0.01, targets=ReserveTargets(winter=0.45)
    )
    assert floors[0] == pytest.approx(0.45)
    assert basis == "target"


@pytest.mark.parametrize(("level", "name"), _LEVELS)
@pytest.mark.parametrize("load", [0.0, 0.05, 0.5, 3.0])
@pytest.mark.parametrize("floor", [0.05, 0.10, 0.5])
def test_never_below_the_physical_floor(level, name, load, floor):
    a = _assess(level, T0, T0 + timedelta(hours=3))
    out, _ = _basis(a, load=load, physical_floor_frac=floor)
    assert min(out) >= floor
