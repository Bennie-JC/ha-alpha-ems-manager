"""Tests for the versioned learned-state schema and its migration."""

from __future__ import annotations

import copy

import pytest

from custom_components.alpha_ems_manager.ems.forecast.state import (
    LEARNED_STATE_VERSION,
    LearnedState,
    UnsupportedVersion,
    migrate,
)


def test_round_trip_with_extra():
    raw = {
        "version": 3,
        "load": {"a": 1.5, "n": 3, "s": "x", "l": [1, 2.0]},
        "pv": {"k": {"z": 1}},
        "thermal": {"t": 2},
        "price": {},
        "battery": {"standby_w": 30.0},
        "weather": {"obs": [1.0, 2.0]},
        "future_key": {"q": [1]},
    }
    state = LearnedState.from_dict(raw)
    assert state.extra == {"future_key": {"q": [1]}}
    assert state.to_dict() == raw
    assert LearnedState.from_dict(state.to_dict()) == state


def test_empty_dict_gives_empty_current_version():
    state = LearnedState.from_dict({})
    assert state == LearnedState(version=LEARNED_STATE_VERSION)
    assert state.version == 3
    assert state.load == state.pv == state.thermal == state.price == {}
    assert state.battery == state.weather == state.extra == {}


def test_nan_resets_only_that_section():
    state = LearnedState.from_dict(
        {
            "load": {"a": 1.0},
            "pv": {"a": [1, {"b": float("nan")}]},
            "thermal": {"x": float("inf")},
        }
    )
    assert state.pv == {}
    assert state.thermal == {}
    assert state.load == {"a": 1.0}


def test_mixed_section_kept_as_is():
    section = {"i": 1, "s": "text", "l": [1, "a", 2.5], "d": {"n": None}}
    assert LearnedState.from_dict({"load": section}).load == section


def test_newer_version_raises():
    with pytest.raises(UnsupportedVersion):
        LearnedState.from_dict({"version": LEARNED_STATE_VERSION + 1})


@pytest.mark.parametrize("bad", [-1, "1", 1.0, True, None])
def test_invalid_version_raises_value_error(bad):
    with pytest.raises(ValueError, match="invalid"):
        LearnedState.from_dict({"version": bad})
    with pytest.raises(ValueError, match="invalid"):
        migrate({}, bad)


def test_missing_version_migrates_to_current():
    out = migrate({"load": {"a": 1}, "other": 5}, 0)
    assert out == {
        "load": {"a": 1},
        "other": 5,
        "battery": {},
        "weather": {},
        "version": 3,
    }
    state = LearnedState.from_dict({"load": {"a": 1}, "other": 5})
    assert state.version == 3 and state.extra == {"other": 5}
    assert state.battery == {} and state.weather == {}


def test_version_two_migrates_to_three_keeping_sections():
    raw = {
        "version": 2,
        "load": {"a": [1]},
        "pv": {"b": 2},
        "thermal": {},
        "price": {},
        "battery": {"standby_w": 30.0},
        "z": {"q": 1},
    }
    snapshot = copy.deepcopy(raw)
    state = LearnedState.from_dict(raw)
    assert raw == snapshot
    assert state.version == 3
    assert state.weather == {}
    assert state.load == {"a": [1]}
    assert state.pv == {"b": 2}
    assert state.battery == {"standby_w": 30.0}
    assert state.extra == {"z": {"q": 1}}


def test_weather_section_round_trips():
    state = LearnedState(weather={"obs": [{"t": 1, "v": 2.5}], "step": None})
    assert LearnedState.from_dict(state.to_dict()) == state
    assert state.to_dict()["weather"] == state.weather


def test_v3_unknown_keys_kept():
    raw = {"version": 3, "weather": {"a": 1}, "future": {"x": 1}, "y": 2}
    state = LearnedState.from_dict(raw)
    assert state.extra == {"future": {"x": 1}, "y": 2}
    assert state.weather == {"a": 1}


def test_nan_weather_section_resets_only_itself():
    state = LearnedState.from_dict(
        {"version": 3, "load": {"a": 1.0}, "weather": {"o": [float("nan")]}}
    )
    assert state.weather == {}
    assert state.load == {"a": 1.0}


def test_version_one_migrates_to_three_keeping_sections():
    raw = {
        "version": 1,
        "load": {"a": [1]},
        "pv": {"b": 2},
        "thermal": {"c": 3},
        "price": {"d": 4},
        "z": 5,
    }
    snapshot = copy.deepcopy(raw)
    state = LearnedState.from_dict(raw)
    assert raw == snapshot
    assert state.version == 3 and state.battery == {}
    assert state.weather == {}
    assert (state.load, state.pv, state.thermal, state.price, state.extra) == (
        {"a": [1]},
        {"b": 2},
        {"c": 3},
        {"d": 4},
        {"z": 5},
    )


def test_battery_section_round_trips():
    state = LearnedState(battery={"standby_w": 30.0, "round_trip": None})
    assert LearnedState.from_dict(state.to_dict()) == state
    with pytest.raises(UnsupportedVersion):
        LearnedState.from_dict({"version": 4})


def test_migrate_does_not_mutate_input():
    raw = {"load": {"a": [1]}}
    out = migrate(raw, 0)
    out["load"]["a"].append(2)
    assert raw == {"load": {"a": [1]}}


def test_serialised_key_set_is_pinned():
    assert set(LearnedState().to_dict()) == {
        "version",
        "load",
        "pv",
        "thermal",
        "price",
        "battery",
        "weather",
    }
    assert set(LearnedState(extra={"z": 1}).to_dict()) == {
        "version",
        "load",
        "pv",
        "thermal",
        "price",
        "battery",
        "weather",
        "z",
    }


def test_challenger_gate_in_extra_round_trips_without_version_change():
    raw = {
        "version": LEARNED_STATE_VERSION,
        "load": {},
        "pv": {},
        "thermal": {},
        "price": {},
        "battery": {},
        "weather": {},
        "challenger": {"streak": 5, "last_day": "2026-01-05", "switched": False},
        "future_key": {"q": 1},
    }
    state = LearnedState.from_dict(raw)
    assert state.version == LEARNED_STATE_VERSION
    assert state.to_dict() == raw


def test_cop_roundtrip():
    cop = {
        "heating": {"status": "learned", "c0": 3.1, "c1": 0.07},
        "cooling": {"status": "default", "c0": 6.0, "c1": -0.08},
        "status": "partial",
    }
    state = LearnedState(thermal={"cop": cop, "rc": {"status": "default"}})
    back = LearnedState.from_dict(state.to_dict())
    assert back.thermal["cop"] == cop
    assert back.thermal["rc"] == {"status": "default"}


def test_weather_issues_roundtrip():
    from custom_components.alpha_ems_manager.ems.forecast.weather_errors import (
        push_issue,
    )

    issue = {
        "issued_at": "2026-01-05T06:00:00+00:00",
        "start": "2026-01-05T06:00:00+00:00",
        "step_minutes": 15,
        "t_c": [1.5, 2.5],
    }
    state = LearnedState(weather=push_issue({}, issue))
    again = LearnedState.from_dict(state.to_dict())
    assert again.weather == state.weather
    assert again.weather["issues"][0]["t_c"] == [1.5, 2.5]
