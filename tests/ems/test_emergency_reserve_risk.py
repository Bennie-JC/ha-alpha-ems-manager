"""Tests for the emergency reserve risk-level model."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.emergency_reserve.risk import (
    RiskConfig,
    assess_risk,
    season_levels_per_step,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
    Interruption,
    RiskLevel,
    SourceReport,
    SourceStatus,
    WarningLevel,
    WeatherWarning,
)

NOW = datetime(2027, 1, 5, 12, 0, tzinfo=UTC)
H = timedelta(hours=1)
MILD = [10.0] * 24
COLD = [1.0] * 24


def report(
    source_id="dso",
    status=SourceStatus.OK,
    age=timedelta(minutes=5),
    max_age=H,
    warnings=(),
    interruptions=(),
):
    return SourceReport(
        source_id=source_id,
        status=status,
        fetched_at=None if age is None else NOW - age,
        max_age=max_age,
        warnings=tuple(warnings),
        interruptions=tuple(interruptions),
    )


def interruption(start, end=None, duration=None, planned=True):
    return Interruption(start, end, duration, planned, "dso", None)


def warn(level, phenomenon="wind", start=NOW - H, end=NOW + 6 * H):
    return WeatherWarning(phenomenon, level, start, end, None)


def test_normal_and_winter():
    assert assess_risk(NOW, [], MILD, None, RiskConfig()).level is RiskLevel.NORMAL
    assert assess_risk(NOW, [], COLD, None, RiskConfig()).level is RiskLevel.WINTER
    assert assess_risk(NOW, [], None, None, RiskConfig()).level is RiskLevel.NORMAL


def test_warning_levels():
    yellow = report(warnings=[warn(WarningLevel.YELLOW)])
    orange = report(warnings=[warn(WarningLevel.ORANGE, "thunderstorm")])
    red = report(warnings=[warn(WarningLevel.RED, "ice")])
    other = report(warnings=[warn(WarningLevel.RED, "fog")])
    assert assess_risk(NOW, [yellow], MILD, None).level is RiskLevel.ELEVATED
    assert assess_risk(NOW, [orange], MILD, None).level is RiskLevel.STORM
    assert assess_risk(NOW, [red], MILD, None).level is RiskLevel.STORM
    assert assess_risk(NOW, [other], MILD, None).level is RiskLevel.NORMAL


def test_announced_and_highest_wins():
    soon = interruption(NOW + 10 * H, NOW + 12 * H)
    far = interruption(NOW + 60 * H, NOW + 62 * H)
    storm = report("knmi", warnings=[warn(WarningLevel.RED)])
    result = assess_risk(NOW, [storm, report(interruptions=[soon])], COLD, None)
    assert result.level is RiskLevel.ANNOUNCED
    assert result.window_start == NOW + 10 * H
    assert result.window_end == NOW + 12 * H
    assert "dso" in result.reason
    assert assess_risk(NOW, [report(interruptions=[far])], MILD, None).level is (
        RiskLevel.NORMAL
    )


def test_ongoing_unplanned_outage_is_elevated():
    out = interruption(NOW - H, NOW + H, planned=False)
    result = assess_risk(NOW, [report(interruptions=[out])], MILD, None)
    assert result.level is RiskLevel.ELEVATED


def test_unknown_end_uses_default_duration_and_says_so():
    item = interruption(NOW + H)
    result = assess_risk(NOW, [report(interruptions=[item])], MILD, None)
    assert result.window_end == NOW + H + timedelta(hours=4)
    assert result.expected_duration == timedelta(hours=4)
    assert "default duration" in result.reason
    known = interruption(NOW + H, duration=timedelta(hours=2))
    result = assess_risk(NOW, [report(interruptions=[known])], MILD, None)
    assert result.window_end == NOW + 3 * H
    assert "default" not in result.reason


def test_raise_immediate_lower_waits_for_window_end_plus_dwell():
    item = interruption(NOW + H, NOW + 3 * H)
    rep = [report(interruptions=[item], max_age=24 * H)]
    state = assess_risk(NOW, rep, MILD, None)
    assert state.level is RiskLevel.ANNOUNCED
    # Source clears while the window is still open: hold.
    held = assess_risk(NOW + 2 * H, [], MILD, state)
    assert held.level is RiskLevel.ANNOUNCED and held.since == state.since
    # Window ended and dwell (since NOW) met: lower.
    assert assess_risk(NOW + 3 * H, [], MILD, state).level is RiskLevel.NORMAL
    # Raised only 5 min before the window end: dwell not met after the end.
    t_raise = NOW + 175 * timedelta(minutes=1)
    fresh = assess_risk(t_raise, rep, MILD, None)
    assert fresh.level is RiskLevel.ANNOUNCED
    t_end = NOW + 181 * timedelta(minutes=1)
    held = assess_risk(t_end, [], MILD, fresh)
    assert held.level is RiskLevel.ANNOUNCED
    assert held.reason.count("holding") == 1
    again = assess_risk(t_end, [], MILD, held)
    assert again.reason.count("holding") == 1
    done = assess_risk(t_raise + 2 * H, [], MILD, held)
    assert done.level is RiskLevel.NORMAL and done.since > held.since


def test_lowering_steps_down_to_season_level():
    prev = assess_risk(NOW, [report(warnings=[warn(WarningLevel.RED)])], COLD, None)
    assert prev.level is RiskLevel.STORM
    later = NOW + 8 * H  # warning ended at +6h, dwell met
    assert assess_risk(later, [], COLD, prev).level is RiskLevel.WINTER


def test_stale_source_keeps_data_within_double_max_age_then_falls_back():
    storm = [warn(WarningLevel.RED)]
    within = report(
        status=SourceStatus.STALE, age=timedelta(minutes=90), warnings=storm
    )
    result = assess_risk(NOW, [within], MILD, None)
    assert result.level is RiskLevel.STORM
    beyond = report(status=SourceStatus.STALE, age=3 * H, warnings=storm)
    prev = assess_risk(NOW - 4 * H, [], MILD, None)
    out = assess_risk(NOW, [beyond], MILD, prev)
    assert out.level is RiskLevel.NORMAL
    assert "dso" in out.reason and "stale" in out.reason
    assert out.reason_code == "stale_source:dso"


def test_never_fetched_source_is_unavailable_not_stale():
    never = report(status=SourceStatus.ERROR, age=None)
    out = assess_risk(NOW, [never], MILD, None)
    assert out.reason_code == "source_unavailable:dso"
    aged = report(source_id="b", status=SourceStatus.STALE, age=3 * H)
    mixed = assess_risk(NOW, [never, aged], MILD, None)
    assert mixed.reason_code == "stale_source:multiple"
    other = report(source_id="c", status=SourceStatus.ERROR, age=None)
    both = assess_risk(NOW, [never, other], MILD, None)
    assert both.reason_code == "source_unavailable:multiple"


def test_stale_beyond_grace_drops_hold_from_that_source():
    first = assess_risk(
        NOW - 3 * H,
        [report(warnings=[warn(WarningLevel.RED, end=NOW + 5 * H)])],
        COLD,
        None,
    )
    assert first.level is RiskLevel.STORM
    dead = report(status=SourceStatus.UNAVAILABLE, age=None)
    out = assess_risk(NOW, [dead], COLD, first)
    assert out.level is RiskLevel.WINTER
    assert "dso" in out.reason


def test_stale_note_is_added_when_other_source_drives_level():
    dead = report("knmi", status=SourceStatus.ERROR, age=None)
    ok = report(interruptions=[interruption(NOW + H, NOW + 2 * H)])
    result = assess_risk(NOW, [dead, ok], MILD, None)
    assert result.level is RiskLevel.ANNOUNCED
    assert "knmi" in result.reason


def test_not_configured_is_ignored_silently():
    nc = report("knmi", status=SourceStatus.NOT_CONFIGURED, age=None)
    result = assess_risk(NOW, [nc], MILD, None)
    assert result.level is RiskLevel.NORMAL
    assert "knmi" not in result.reason
    assert result.reason_code == "normal"


def _level_cases():
    soon = interruption(NOW + 2 * H, NOW + 4 * H)
    unplanned = interruption(NOW - H, NOW + 4 * H, planned=False)
    return [
        (RiskLevel.NORMAL, [], MILD),
        (RiskLevel.WINTER, [], COLD),
        (RiskLevel.ELEVATED, [report(warnings=[warn(WarningLevel.YELLOW)])], MILD),
        (RiskLevel.ELEVATED, [report(interruptions=[unplanned])], MILD),
        (RiskLevel.STORM, [report(warnings=[warn(WarningLevel.ORANGE)])], MILD),
        (RiskLevel.ANNOUNCED, [report(interruptions=[soon])], MILD),
    ]


@pytest.mark.parametrize(("level", "reports", "temps"), _level_cases())
def test_each_level_activates_and_falls_back_after_the_dwell(level, reports, temps):
    state = assess_risk(NOW, reports, temps, None)
    assert state.level is level
    if level is RiskLevel.NORMAL:
        return
    # Source gone: held while the window is open or the dwell is not met.
    soon_after = assess_risk(NOW + timedelta(minutes=30), [], MILD, state)
    assert soon_after.level is level
    # Window over and dwell met: back to normal.
    done = assess_risk(NOW + 8 * H, [], MILD, state)
    assert done.level is RiskLevel.NORMAL


def test_expired_source_releases_its_level_at_once():
    rep = report(warnings=[warn(WarningLevel.RED)], age=timedelta(minutes=5))
    state = assess_risk(NOW, [rep], MILD, None)
    assert state.level is RiskLevel.STORM
    later = NOW + 3 * H  # report older than 2x max_age
    released = assess_risk(later, [rep], MILD, state)
    assert released.level is RiskLevel.NORMAL


def test_missing_forecast_stays_normal_with_a_visible_reason():
    for temps in (None, []):
        result = assess_risk(NOW, [], temps, None)
        assert result.level is RiskLevel.NORMAL
        assert result.reason_code == "no_temperature_forecast"
        assert "forecast" in result.reason


def _held_storm():
    held = report(
        source_id="a", warnings=[warn(WarningLevel.RED)], age=timedelta(minutes=5)
    )
    prev = assess_risk(NOW, [held], MILD, None)
    assert prev.level is RiskLevel.STORM
    return held, prev


def test_unrelated_expired_source_leaves_a_held_level_untouched():
    # Complements test_expired_source_releases_its_level_at_once: there the
    # expired source is the cause; here another source expires.
    held, prev = _held_storm()
    other = report(source_id="b", status=SourceStatus.STALE, age=3 * H)
    with_other = assess_risk(NOW, [held, other], MILD, prev)
    assert with_other.level is RiskLevel.STORM
    assert with_other.level == assess_risk(NOW, [held], MILD, prev).level


def test_error_status_on_a_held_level_never_raises_it():
    _, prev = _held_storm()
    failing = report(
        source_id="a",
        status=SourceStatus.ERROR,
        age=timedelta(minutes=30),
        warnings=[warn(WarningLevel.RED)],
    )
    out = assess_risk(NOW, [failing], MILD, prev)
    assert out.level <= prev.level


@pytest.mark.parametrize(
    ("temp", "level", "reason"),
    [
        (4.9, RiskLevel.WINTER, None),
        (5.0, RiskLevel.NORMAL, None),
        (5.1, RiskLevel.NORMAL, None),
        (None, RiskLevel.NORMAL, "no_temperature_forecast"),
    ],
)
def test_season_level_boundary(temp, level, reason):
    temps = None if temp is None else [temp] * 24
    result = assess_risk(NOW, [], temps, None, RiskConfig())
    assert result.season_level is level
    assert result.level is level
    if reason:
        assert result.reason_code == reason


@pytest.mark.parametrize(
    "rep",
    [
        report(warnings=[warn(WarningLevel.YELLOW)]),
        report(warnings=[warn(WarningLevel.RED, "ice")]),
        report(interruptions=[interruption(NOW + H, NOW + 3 * H)]),
    ],
)
def test_season_level_is_kept_apart_from_a_winning_window(rep):
    result = assess_risk(NOW, [rep], COLD, None)
    assert result.level > RiskLevel.WINTER
    assert result.season_level is RiskLevel.WINTER
    assert assess_risk(NOW, [rep], MILD, None).season_level is RiskLevel.NORMAL


def test_season_level_follows_current_call_when_winter_ends_during_held_window():
    held = report(warnings=[warn(WarningLevel.RED, "ice")])
    prev = assess_risk(NOW, [held], COLD, None)
    assert prev.level is RiskLevel.STORM
    assert prev.season_level is RiskLevel.WINTER
    later = NOW + H
    result = assess_risk(later, [report(age=timedelta(minutes=5))], MILD, prev)
    assert "holding" in result.reason
    assert result.level is RiskLevel.STORM
    assert result.season_level is RiskLevel.NORMAL


def _pts(temps, start=None):
    start = start or datetime(2027, 1, 5, tzinfo=UTC)
    return [(start + timedelta(hours=i), t) for i, t in enumerate(temps)]


@pytest.mark.parametrize(
    ("temp", "level"),
    [(4.9, RiskLevel.WINTER), (5.0, RiskLevel.NORMAL), (5.1, RiskLevel.NORMAL)],
)
def test_per_step_season_boundary_matches_the_horizon_season(temp, level):
    start = datetime(2027, 1, 5, tzinfo=UTC)
    levels, reason = season_levels_per_step([start], _pts([temp] * 24), RiskConfig())
    assert levels == (level,)
    assert reason == "per_step_forecast"


def test_per_step_season_mild_to_cold_and_cold_to_mild():
    t0 = datetime(2027, 1, 5, tzinfo=UTC)
    steps = [t0 + timedelta(hours=h) for h in (0, 24, 48)]
    mild_cold = _pts([12.0] * 24 + [0.0] * 48)
    assert season_levels_per_step(steps, mild_cold)[0] == (
        RiskLevel.NORMAL,
        RiskLevel.WINTER,
        RiskLevel.WINTER,
    )
    cold_mild = _pts([0.0] * 24 + [12.0] * 48)
    assert season_levels_per_step(steps, cold_mild)[0] == (
        RiskLevel.WINTER,
        RiskLevel.NORMAL,
        RiskLevel.NORMAL,
    )


def test_per_step_season_window_is_the_24_h_from_each_step():
    t0 = datetime(2027, 1, 5, tzinfo=UTC)
    # Mean from step 0 is 5.0 (normal); 12 h later only the cold half is left.
    pts = _pts([10.0] * 12 + [0.0] * 12 + [0.0] * 12)
    levels, _ = season_levels_per_step([t0, t0 + timedelta(hours=12)], pts)
    assert levels == (RiskLevel.NORMAL, RiskLevel.WINTER)


def test_per_step_season_missing_tail_falls_back_to_the_horizon_mean():
    t0 = datetime(2027, 1, 5, tzinfo=UTC)
    steps = [t0, t0 + timedelta(hours=60)]
    levels, _ = season_levels_per_step(steps, _pts([0.0] * 12))
    assert levels == (RiskLevel.WINTER, RiskLevel.WINTER)
    levels, _ = season_levels_per_step(steps, _pts([12.0] * 12))
    assert levels == (RiskLevel.NORMAL, RiskLevel.NORMAL)


def test_per_step_season_without_any_data_is_normal_with_reason():
    t0 = datetime(2027, 1, 5, tzinfo=UTC)
    levels, reason = season_levels_per_step([t0, t0], [])
    assert levels == (RiskLevel.NORMAL, RiskLevel.NORMAL)
    assert reason == "no_temperature_forecast"
