"""Restart marker validity, cold-start hysteresis and the first-action gate."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.planner.fallback import (
    RECOVERY_CYCLES,
    FallbackChain,
    FallbackReason,
)
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome
from custom_components.alpha_ems_manager.ems.planner.restart_marker import (
    FirstActionGate,
    build_marker,
    marker_valid,
    options_hash,
)

NOW = datetime(2027, 1, 5, 10, 0, tzinfo=UTC)
CYCLE = timedelta(minutes=15)
OPTS = options_hash({"a": 1, "b": "x"})


def _marker(age=timedelta(minutes=5), release="1.0.0", opts=OPTS, profile=3):
    return build_marker(NOW - age, release, opts, profile)


def _valid(raw, release="1.0.0", opts=OPTS, profile=3):
    return marker_valid(raw, NOW, release, opts, profile, CYCLE)


def test_fresh_matching_marker_is_valid():
    assert _valid(_marker())
    assert _valid(_marker(age=CYCLE))


def test_marker_older_than_one_cycle_is_invalid():
    assert not _valid(_marker(age=CYCLE + timedelta(seconds=1)))


def test_marker_from_the_future_is_invalid():
    assert not _valid(_marker(age=-timedelta(minutes=1)))


def test_other_release_version_is_invalid():
    assert not _valid(_marker(), release="1.0.1")


def test_other_options_hash_is_invalid():
    assert not _valid(_marker(), opts=options_hash({"a": 2, "b": "x"}))


def test_other_profile_version_is_invalid():
    assert not _valid(_marker(), profile=4)


@pytest.mark.parametrize(
    "raw",
    [
        None,
        {},
        "junk",
        [],
        {"last_ok_at": "nope", "release_version": "1.0.0"},
        {**_marker(), "last_ok_at": "2027-01-05T09:55:00"},
        {**_marker(), "last_ok_at": 5},
    ],
)
def test_missing_or_malformed_marker_is_invalid_and_never_raises(raw):
    assert _valid(raw) is False


def test_options_hash_is_stable_and_order_independent():
    assert options_hash({"a": 1, "b": 2}) == options_hash({"b": 2, "a": 1})
    assert options_hash(None) == options_hash({})


def _ok():
    return PlannerOutcome(plan=None, status="ok", solve_ms=1.0, trigger="x")


def test_cold_start_applies_the_three_cycle_hysteresis():
    chain = FallbackChain(resumed=False)
    reasons = [chain.update("ems_lp", _ok()).reason for _ in range(4)]
    assert reasons[:2] == [FallbackReason.LP_RECOVERING] * 2
    assert reasons[2:] == [FallbackReason.LP_OK] * 2


def test_resumed_chain_steers_at_the_first_ok_cycle():
    chain = FallbackChain(resumed=True)
    assert chain.ok_streak == RECOVERY_CYCLES
    assert chain.update("ems_lp", _ok()).reason is FallbackReason.LP_OK


def test_gate_passes_only_with_all_four_guards():
    assert not FirstActionGate().passed
    assert FirstActionGate(True, True, True, True).passed
    for i in range(4):
        flags = [True] * 4
        flags[i] = False
        assert not FirstActionGate(*flags).passed
