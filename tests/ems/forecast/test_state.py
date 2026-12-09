"""Tests for the versioned learned-state schema and its migration."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.forecast.state import (
    LEARNED_STATE_VERSION,
    LearnedState,
    UnsupportedVersion,
    migrate,
)


def test_round_trip_with_extra():
    raw = {
        "version": 1,
        "load": {"a": 1.5, "n": 3, "s": "x", "l": [1, 2.0]},
        "pv": {"k": {"z": 1}},
        "thermal": {"t": 2},
        "price": {},
        "future_key": {"q": [1]},
    }
    state = LearnedState.from_dict(raw)
    assert state.extra == {"future_key": {"q": [1]}}
    assert state.to_dict() == raw
    assert LearnedState.from_dict(state.to_dict()) == state


def test_empty_dict_gives_empty_version_one():
    state = LearnedState.from_dict({})
    assert state == LearnedState(version=1)
    assert state.load == state.pv == state.thermal == state.price == state.extra == {}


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


def test_missing_version_migrates_to_one():
    out = migrate({"load": {"a": 1}, "other": 5}, 0)
    assert out == {"load": {"a": 1}, "other": 5, "version": 1}
    state = LearnedState.from_dict({"load": {"a": 1}, "other": 5})
    assert state.version == 1 and state.extra == {"other": 5}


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
    }
    assert set(LearnedState(extra={"z": 1}).to_dict()) == {
        "version",
        "load",
        "pv",
        "thermal",
        "price",
        "z",
    }
