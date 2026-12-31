"""source_kind of the expected EV day sensors: plan, user_set or history (#4999)."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module

TZ = ZoneInfo("Europe/Amsterdam")
NOW = datetime(2026, 6, 9, 12, 0, tzinfo=TZ)
EV_DAY = {d.key: d for d in sensor_module.EXPECTATION_EV_DAY_SENSORS}


@pytest.fixture(autouse=True)
def _pin_now(monkeypatch):
    monkeypatch.setattr(sensor_module.dt_util, "now", lambda *a, **k: NOW)


def _plan(day_offset=1, kw=4.0, quarters=8):
    start = datetime(2026, 6, 9, 0, 0, tzinfo=TZ)
    series = [0.0] * 192
    first = 96 * day_offset + 32
    for i in range(first, first + quarters):
        series[i] = kw
    return start, tuple(series)


def _pattern_days():
    tomorrow = NOW.date() + timedelta(days=1)
    return {
        tomorrow - timedelta(days=7 * k): SimpleNamespace(ev_total_kwh=10.0)
        for k in range(1, 8)
    }


def _coordinator(*, plan=None, target_source=None, reason="charging", days=None):
    view = SimpleNamespace(reason=reason, plan_target_source=target_source, status=None)
    return SimpleNamespace(
        ems_shadow=SimpleNamespace(_ev_plan=plan, ev_view=view),
        store=SimpleNamespace(days=days or {}),
        entry=SimpleNamespace(entry_id="e1", title="t", data={}, options={}),
        data=None,
        last_update_success=True,
    )


@pytest.mark.parametrize(
    ("target_source", "kind"),
    [
        ("car_limit", "plan"),
        ("option", "plan"),
        (None, "plan"),
        ("override", "user_set"),
    ],
)
@pytest.mark.parametrize(
    ("key", "offset", "kwh"),
    [("expected_ev_tomorrow", 1, 8.0), ("expected_ev_today", 0, 8.0)],
)
def test_connected_plan_maps_target_source_to_kind(
    target_source, kind, key, offset, kwh
):
    c = _coordinator(plan=_plan(offset), target_source=target_source)
    assert EV_DAY[key].value_fn(c) == pytest.approx(kwh)
    attrs = EV_DAY[key].attributes_fn(c)
    assert attrs["source_kind"] == kind
    assert attrs["source"] == "plan"
    assert attrs["reason"] == "planned"


def test_today_and_tomorrow_read_their_own_day_of_the_plan():
    c = _coordinator(plan=_plan(1))
    assert EV_DAY["expected_ev_tomorrow"].value_fn(c) == pytest.approx(8.0)
    assert EV_DAY["expected_ev_today"].value_fn(c) is None


def test_no_car_reliable_pattern_is_history():
    c = _coordinator(reason="not_connected", days=_pattern_days())
    sensor = EV_DAY["expected_ev_tomorrow"]
    assert sensor.value_fn(c) == pytest.approx(10.0)
    attrs = sensor.attributes_fn(c)
    assert attrs["source"] == "pattern"
    assert attrs["source_kind"] == "history"
    assert attrs["reason"] == "reliable_pattern"
    assert attrs["reliability_percent"] == 100
    assert "applicable" not in attrs


def test_connected_reliable_pattern_is_history_too():
    c = _coordinator(days=_pattern_days())
    assert EV_DAY["expected_ev_tomorrow"].attributes_fn(c)["source_kind"] == "history"


def test_no_car_unreliable_pattern_is_empty_with_too_few_sessions():
    c = _coordinator(reason="not_connected")
    sensor = EV_DAY["expected_ev_tomorrow"]
    assert sensor.value_fn(c) is None
    attrs = sensor.attributes_fn(c)
    assert attrs["unavailable_reason"] == "too_few_sessions"
    assert "too few sessions" in attrs["unavailable_reason_text"]
    assert attrs["sessions_used"] == 0
    assert "source_kind" not in attrs


@pytest.mark.parametrize("target_source", ["override", "car_limit"])
def test_stale_plan_without_a_car_never_yields_plan(target_source):
    c = _coordinator(plan=_plan(1), target_source=target_source, reason="not_connected")
    sensor = EV_DAY["expected_ev_tomorrow"]
    assert sensor.value_fn(c) is None
    assert "source_kind" not in sensor.attributes_fn(c)
    c.store.days = _pattern_days()
    assert sensor.value_fn(c) == pytest.approx(10.0)
    assert sensor.attributes_fn(c)["source_kind"] == "history"


def test_no_value_has_no_source_kind():
    c = _coordinator()
    assert "source_kind" not in EV_DAY["expected_ev_today"].attributes_fn(c)


# --- #5205: no car, unreliable pattern, stored sessions ----------------------


def _sessions(n, today=None):
    today = today or NOW.date()
    from custom_components.alpha_ems_manager.ems.ev.sessions import (
        ChargeSession,
        season_key,
    )

    out = []
    for i in range(n):
        d = today - timedelta(days=2 + 3 * i)
        start = datetime(d.year, d.month, d.day, 6 + 4 * (i % 3))
        out.append(
            ChargeSession(start, d.weekday(), start.hour, 10.0, 7.0, season_key(start))
        )
    return out


@pytest.mark.parametrize("key", ["expected_ev_today", "expected_ev_tomorrow"])
@pytest.mark.parametrize(("n", "pct"), [(3, 12), (4, 17), (5, 21)])
def test_ac1_ac2_no_car_sessions_give_low_confidence_value(key, n, pct):
    c = _coordinator(reason="not_connected")
    c.ev_sessions = _sessions(n)
    sensor = EV_DAY[key]
    value = sensor.value_fn(c)
    assert isinstance(value, float) and value >= 0.0
    attrs = sensor.attributes_fn(c)
    assert attrs["source"] == "sessions"
    assert attrs["source_kind"] == "history"
    assert attrs["reason"] == "few_sessions_low_confidence"
    assert attrs["sessions_used"] == n
    assert attrs["confidence_percent"] == pct
    assert attrs["unavailable_reason"] is None
    assert "applicable" not in attrs  # AC-8: not marked while a value is shown
    parts = attrs["day_parts_kwh"]
    assert set(parts) == {"night", "morning", "afternoon", "evening"}
    assert sum(parts.values()) == pytest.approx(value, abs=0.01)


def test_ac1_ac2_tomorrow_value_is_positive_and_reason_from_six():
    c = _coordinator(reason="not_connected")
    c.ev_sessions = _sessions(8)
    sensor = EV_DAY["expected_ev_tomorrow"]
    attrs = sensor.attributes_fn(c)
    assert attrs["reason"] == "session_pattern"
    assert attrs["confidence_percent"] == 33
    assert attrs["sessions_used"] == 8


def test_ac5_no_car_two_sessions_stay_unknown():
    c = _coordinator(reason="not_connected")
    c.ev_sessions = _sessions(2)
    sensor = EV_DAY["expected_ev_tomorrow"]
    assert sensor.value_fn(c) is None
    attrs = sensor.attributes_fn(c)
    assert attrs["unavailable_reason"] == "too_few_sessions"
    assert attrs["reason"] == "too_few_sessions"
    assert attrs["sessions_used"] == 2
    assert "too few sessions" in attrs["unavailable_reason_text"]
    assert "not connected" not in attrs["unavailable_reason_text"].lower()
    assert attrs["applicable"] is False


def test_ac6_no_car_reliable_pattern_beats_sessions():
    c = _coordinator(reason="not_connected", days=_pattern_days())
    c.ev_sessions = _sessions(4)
    attrs = EV_DAY["expected_ev_tomorrow"].attributes_fn(c)
    assert EV_DAY["expected_ev_tomorrow"].value_fn(c) == pytest.approx(10.0)
    assert attrs["source"] == "pattern"
    assert "sessions_used" not in attrs


def test_ac6_connected_plan_beats_sessions():
    c = _coordinator(plan=_plan(1))
    c.ev_sessions = _sessions(4)
    assert EV_DAY["expected_ev_tomorrow"].value_fn(c) == pytest.approx(8.0)
    assert EV_DAY["expected_ev_tomorrow"].attributes_fn(c)["source"] == "plan"


def test_ac6_connected_unreliable_pattern_ignores_sessions():
    c = _coordinator()
    c.ev_sessions = _sessions(4)
    assert EV_DAY["expected_ev_tomorrow"].value_fn(c) is None


def test_ac6_todays_session_never_feeds_tomorrow_in_sensor():
    c = _coordinator(reason="not_connected")
    c.ev_sessions = [
        *_sessions(2),
        *_sessions(1, today=NOW.date() + timedelta(days=2)),
    ]
    sensor = EV_DAY["expected_ev_tomorrow"]
    assert sensor.value_fn(c) is None
    assert sensor.attributes_fn(c)["sessions_used"] == 2


def test_ac1_tomorrow_value_is_positive_for_a_charging_weekday():
    from custom_components.alpha_ems_manager.ems.ev.sessions import (
        ChargeSession,
        season_key,
    )

    tomorrow = NOW.date() + timedelta(days=1)
    c = _coordinator(reason="not_connected")
    c.ev_sessions = []
    for i in range(4):
        d = tomorrow - timedelta(days=7 * (i + 1))
        start = datetime(d.year, d.month, d.day, 19)
        c.ev_sessions.append(
            ChargeSession(start, d.weekday(), 19, 10.0, 7.0, season_key(start))
        )
    assert EV_DAY["expected_ev_tomorrow"].value_fn(c) > 0.0
    parts = EV_DAY["expected_ev_tomorrow"].attributes_fn(c)["day_parts_kwh"]
    assert parts["evening"] > 0.0 and parts["night"] == 0.0
