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


# --- session cost and coverage (#4261) -------------------------------------


def test_session_kwh_and_cost_accumulate_per_cycle():  # AC-1
    t = RunningEnergy()
    t.update(T0, T0, 6.0, None, 0.20)
    t.update(T0 + timedelta(seconds=600 - 300), T0, 6.0, None, 0.20)  # 0.5 kWh
    t.update(T0 + timedelta(seconds=600), T0, 6.0, None, 0.40)  # 0.5 kWh
    assert t.session_kwh == pytest.approx(1.0)
    assert t.session_cost_eur == pytest.approx(0.5 * 0.20 + 0.5 * 0.40)
    assert t.coverage == 1.0


def test_unknown_price_lowers_coverage_not_cost():  # AC-3
    t = RunningEnergy()
    t.update(T0, T0, 6.0, None, 0.20)
    t.update(T0 + timedelta(seconds=300), T0, 6.0, None, 0.20)
    t.update(T0 + timedelta(seconds=600), T0, 6.0, None, None)
    t.update(T0 + timedelta(seconds=900), T0, 6.0, None, float("nan"))
    assert t.session_kwh == pytest.approx(1.5)
    assert t.session_cost_eur == pytest.approx(0.5 * 0.20)  # unknown is not 0 cost
    assert t.coverage == pytest.approx(1 / 3, abs=1e-4)
    assert RunningEnergy().coverage is None


def test_session_totals_survive_a_new_soc_reading_but_not_a_new_session():
    t = RunningEnergy()
    t.update(T0, T0, 6.0, None, 0.2)
    t.update(T0 + timedelta(seconds=300), T0, 6.0, None, 0.2)
    later = T0 + timedelta(minutes=30)
    t.update(later, T0, 6.0, 1.0, 0.2)  # newer SoC reading restarts kwh
    assert t.kwh == 0.0
    assert t.session_kwh == pytest.approx(0.5)
    fresh_since = later + timedelta(minutes=10)
    t.update(fresh_since + timedelta(seconds=60), fresh_since, 6.0, None, 0.2)
    assert t.session_kwh == 0.0 and t.session_cost_eur == 0.0


def test_snapshot_restore_roundtrip_continues_totals():  # AC-2
    t = RunningEnergy()
    t.update(T0, T0, 6.0, None, 0.2)
    t.update(T0 + timedelta(seconds=300), T0, 6.0, None, 0.2)
    now = T0 + timedelta(seconds=360)
    data = {
        **t.snapshot(),
        "running_since": T0.isoformat(),
        "saved_at": now.isoformat(),
    }
    assert data["coverage"] == 1.0
    fresh = RunningEnergy()
    assert fresh.restore(data, now) == T0
    fresh.update(now, T0, 6.0, None, 0.2)  # 60 s = 0.1 kWh more
    assert fresh.session_kwh == pytest.approx(0.6)
    assert fresh.session_cost_eur == pytest.approx(0.12)


def test_old_record_without_new_fields_loads_with_defaults():  # AC-4
    now = T0 + timedelta(hours=1)
    old = _stored(now)
    for key in ("session_kwh", "session_cost_eur", "priced_kwh", "coverage"):
        assert key not in old
    t = RunningEnergy()
    assert t.restore(old, now) is not None
    assert (t.session_kwh, t.session_cost_eur, t.priced_kwh) == (0.0, 0.0, 0.0)
    assert t.coverage is None


@pytest.mark.parametrize(
    "over",
    [
        {"session_kwh": -1.0},
        {"session_kwh": float("nan")},
        {"session_kwh": "1"},
        {"session_cost_eur": float("inf")},
        {"session_cost_eur": True},
        {"priced_kwh": -0.1},
        {"session_kwh": 1.0, "priced_kwh": 2.0},
    ],
)
def test_restore_rejects_malformed_session_totals(over):  # AC-4
    now = T0 + timedelta(hours=2)
    tracker = RunningEnergy()
    assert tracker.restore(_stored(now, **over), now) is None
    assert tracker == RunningEnergy()
