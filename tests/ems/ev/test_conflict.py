"""Tests for ems/ev/conflict.py."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from custom_components.alpha_ems_manager.ems.ev.conflict import detect_conflict

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


def ago(s):
    return NOW - timedelta(seconds=s)


def test_unplanned_charging():
    assert detect_conflict(0.0, True, 7.0, None, NOW) == "unplanned_charging"
    assert detect_conflict(None, None, 3.0, None, NOW) == "unplanned_charging"


def test_planned_charging_is_fine():
    assert detect_conflict(7.0, True, 7.0, (True, ago(900)), NOW) == "none"


def test_external_override_after_foreign_change():
    # we stopped, someone started it
    assert (
        detect_conflict(0.0, True, 7.0, (False, ago(900)), NOW) == "external_override"
    )
    # we started, someone stopped it
    assert (
        detect_conflict(7.0, False, 0.0, (True, ago(900)), NOW) == "external_override"
    )


def test_hysteresis_windows_are_separate():
    # within min_on after a start: lagging observation is no conflict
    assert detect_conflict(7.0, False, 0.0, (True, ago(100)), NOW) == "none"
    assert (
        detect_conflict(7.0, False, 0.0, (True, ago(400)), NOW) == "external_override"
    )
    # min_off is shorter than min_on by default
    assert detect_conflict(0.0, True, 7.0, (False, ago(60)), NOW) == "none"
    assert (
        detect_conflict(0.0, True, 7.0, (False, ago(200)), NOW) == "external_override"
    )


def test_unknown_or_idle_is_none():
    assert detect_conflict(0.0, None, None, None, NOW) == "none"
    assert detect_conflict(0.0, False, 0.0, None, NOW) == "none"
    assert detect_conflict(-1.0, False, None, None, NOW) == "none"
