"""Per-room comfort band (pure)."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from custom_components.alpha_ems_manager.ems.execution.airco import (
    BASE_SETPOINT_MAX_C,
    BASE_SETPOINT_MIN_C,
)
from custom_components.alpha_ems_manager.ems.execution.rooms import Room, room_band


def _room(**kw):
    base = {"id": "r", "name": "R", "airco_entity": "climate.a"}
    base.update(kw)
    return Room(**base)


def _at(hour, minute=0):
    return datetime(2026, 12, 24, hour, minute)


def test_band_follows_day_night_profile():
    room = _room(comfort_temperature_c=21.0)
    day, night = room_band(room, [_at(12), _at(23)], True)
    assert day == (19.0, 23.0)
    assert night == (17.0, 21.0)


def test_custom_day_window_and_night_complement():
    room = _room(day_profile="09:00-18:00")
    assert room_band(room, [_at(8, 59)], True)[0] == (17.0, 21.0)
    assert room_band(room, [_at(9)], True)[0] == (19.0, 23.0)
    room = _room(night_profile="23:00-06:00")
    assert room_band(room, [_at(5)], True)[0] == (17.0, 21.0)
    assert room_band(room, [_at(12)], True)[0] == (19.0, 23.0)


def test_unparseable_profile_uses_default_window():
    room = _room(day_profile="weekday_x", night_profile="???")
    assert room_band(room, [_at(12), _at(3)], True) == [(19.0, 23.0), (17.0, 21.0)]


@pytest.mark.parametrize("away", [False, "off", "not_home", "away"])
def test_away_uses_away_temperature(away):
    room = _room(away_temperature_c=16.0)
    assert room_band(room, [_at(12), _at(3)], away) == [(14.0, 18.0)] * 2


@pytest.mark.parametrize("home", [True, "on", "home"])
def test_home_uses_comfort(home):
    assert room_band(_room(), [_at(12)], home) == [(19.0, 23.0)]


@pytest.mark.parametrize("unknown", [None, "unknown", "unavailable", "", 3, object()])
def test_unknown_presence_uses_comfort(unknown):
    assert room_band(_room(), [_at(12)], unknown) == [(19.0, 23.0)]


def test_timezone_conversion():
    utc = datetime(2026, 12, 24, 22, 30, tzinfo=UTC)
    tz = timezone(timedelta(hours=2))  # 00:30 local = night
    assert room_band(_room(), [utc], True, tz)[0] == (17.0, 21.0)
    assert room_band(_room(), [utc], True, UTC)[0] == (17.0, 21.0)
    noon = datetime(2026, 12, 24, 10, 0, tzinfo=UTC)
    assert room_band(_room(), [noon], True, tz)[0] == (19.0, 23.0)


@pytest.mark.parametrize("comfort", [-50.0, 0.0, 10.0, 21.0, 35.0, 90.0])
@pytest.mark.parametrize("away_c", [-50.0, 10.0, 17.0, 35.0, 90.0])
@pytest.mark.parametrize("presence", [True, False, None])
@pytest.mark.parametrize("hour", [3, 12])
def test_band_ordered_and_in_range(comfort, away_c, presence, hour):
    room = _room(comfort_temperature_c=comfort, away_temperature_c=away_c)
    ((lo, hi),) = room_band(room, [_at(hour)], presence)
    assert BASE_SETPOINT_MIN_C <= lo <= hi <= BASE_SETPOINT_MAX_C


def test_empty_steps():
    assert room_band(_room(), [], True) == []
