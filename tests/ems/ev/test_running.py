"""Energy delivered by a running charge session (#3756)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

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


def _stored(now, **over):
    data = {
        "running_since": (now - timedelta(hours=1)).isoformat(),
        "anchor": (now - timedelta(hours=1)).isoformat(),
        "last": (now - timedelta(seconds=130)).isoformat(),
        "kwh": 2.5,
        "saved_at": (now - timedelta(seconds=120)).isoformat(),
    }
    data.update(over)
    return data


def test_snapshot_restore_round_trip():
    tracker = RunningEnergy()
    assert tracker.snapshot() is None
    tracker.update(T0, T0, 6.0, None)
    tracker.update(T0 + timedelta(seconds=60), T0, 6.0, None)
    snap = tracker.snapshot()
    data = {"running_since": T0.isoformat(), "saved_at": T0.isoformat(), **snap}
    fresh = RunningEnergy()
    assert fresh.restore(data, T0 + timedelta(seconds=90)) == T0
    assert fresh == tracker


def test_restore_gap_boundary():
    now = T0 + timedelta(hours=2)
    for gap, ok in ((900, True), (901, False), (0, True), (-1, False)):
        data = _stored(now, saved_at=(now - timedelta(seconds=gap)).isoformat())
        data["last"] = (now - timedelta(seconds=1000)).isoformat()
        tracker = RunningEnergy()
        assert (tracker.restore(data, now) is not None) is ok
        assert (tracker.kwh == 2.5) is ok


@pytest.mark.parametrize(
    "over",
    [
        {"kwh": -0.1},
        {"kwh": float("nan")},
        {"kwh": float("inf")},
        {"kwh": True},
        {"kwh": "2"},
        {"running_since": "garbage"},
        {"anchor": None},
        {"last": 5},
        {"saved_at": "2027-01-05T22:00:00"},  # naive
        {"last": "2999-01-01T00:00:00+00:00"},
    ],
)
def test_restore_rejects_malformed_data(over):
    now = T0 + timedelta(hours=2)
    tracker = RunningEnergy()
    assert tracker.restore(_stored(now, **over), now) is None
    assert tracker == RunningEnergy()


def test_restore_rejects_non_dict():
    assert RunningEnergy().restore(None, T0) is None
    assert RunningEnergy().restore([1], T0) is None
