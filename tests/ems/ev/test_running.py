"""Energy delivered by a running charge session (#3756)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from custom_components.alpha_ems_manager.ems.ev.running import (
    RunningEnergy,
    session_anchor,
)

T0 = datetime(2027, 1, 5, 22, 0, tzinfo=UTC)


def test_anchor_is_the_later_of_session_start_and_soc_reading():
    now = T0 + timedelta(minutes=30)
    assert session_anchor(T0, now, 10.0) == now - timedelta(minutes=10)
    assert session_anchor(T0, now, 90.0) == T0
    assert session_anchor(T0, now, None) == T0


def test_integrates_power_per_cycle_and_caps_each_interval():
    tracker = RunningEnergy()
    assert tracker.update(T0, T0, 6.0, None) == 0.0
    # 60 s at 6 kW = 0.1 kWh.
    assert round(tracker.update(T0 + timedelta(seconds=60), T0, 6.0, None), 6) == 0.1
    # A one-hour gap counts for 5 minutes only: 6 kW * 300 s = 0.5 kWh more.
    assert (
        round(tracker.update(T0 + timedelta(hours=1, seconds=60), T0, 6.0, None), 6)
        == 0.6
    )


def test_unknown_or_negative_power_adds_nothing_and_not_charging_resets():
    tracker = RunningEnergy()
    tracker.update(T0, T0, 6.0, None)
    assert tracker.update(T0 + timedelta(seconds=60), T0, None, None) == 0.0
    assert tracker.update(T0 + timedelta(seconds=120), T0, -3.0, None) == 0.0
    tracker.update(T0 + timedelta(seconds=180), T0, 6.0, None)
    assert tracker.update(T0 + timedelta(seconds=240), None, 6.0, None) == 0.0
    assert tracker.kwh == 0.0 and tracker.anchor is None


def test_a_newer_soc_reading_restarts_the_integral():
    tracker = RunningEnergy()
    now = T0 + timedelta(minutes=10)
    tracker.update(now, T0, 6.0, 10.0)
    assert tracker.update(now + timedelta(seconds=60), T0, 6.0, 11.0) > 0
    # Fresh reading (age 0): the anchor jumps forward and counting restarts.
    later = now + timedelta(minutes=5)
    assert tracker.update(later, T0, 6.0, 0.0) == 0.0
