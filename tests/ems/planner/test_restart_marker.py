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
    build_plan_snapshot,
    marker_valid,
    options_hash,
    plan_snapshot_valid,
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


# --- plan snapshot ---------------------------------------------------------

MAX_AGE = timedelta(minutes=30)
ANCHOR = NOW - timedelta(minutes=35)


def _snap(solved_ago=timedelta(minutes=5), anchor=ANCHOR, n=8, **kw):
    args = {
        "now": NOW,
        "release_version": "1.0.0",
        "options": OPTS,
        "profile_version": 3,
        "anchor": anchor,
        "solved_at": NOW - solved_ago,
        "battery_kwh": [0.5] * n,
        "grid_kwh": [0.25] * n,
    }
    args.update(kw)
    return build_plan_snapshot(**args)


def _svalid(raw, release="1.0.0", opts=OPTS, profile=3, **kw):
    return plan_snapshot_valid(raw, NOW, release, opts, profile, MAX_AGE, **kw)


def test_snapshot_round_trips_and_drops_elapsed_quarters():
    snap = _snap()
    assert _svalid(snap)
    assert _svalid(snap, soc_kwh=3.2)
    assert len(snap["battery_kwh"]) == 6 and len(snap["grid_kwh"]) == 6
    assert snap["plan_anchor"] == (ANCHOR + 2 * timedelta(minutes=15)).isoformat()
    assert marker_valid(snap, NOW, "1.0.0", OPTS, 3, CYCLE)


def test_snapshot_other_release_options_profile_schema():
    snap = _snap()
    assert not _svalid(snap, release="1.0.1")
    assert not _svalid(snap, opts=options_hash({"a": 2}))
    assert not _svalid(snap, profile=4)
    assert not _svalid({**snap, "plan_schema_version": 2})
    assert not _svalid({**snap, "plan_schema_version": None})


def test_snapshot_too_old():
    assert _svalid(_snap(solved_ago=MAX_AGE))
    assert not _svalid(_snap(solved_ago=MAX_AGE + timedelta(seconds=1)))


def test_snapshot_anchor_in_the_future():
    snap = _snap()
    snap["plan_anchor"] = (NOW + timedelta(minutes=1)).isoformat()
    assert not _svalid(snap)


def test_snapshot_solved_in_the_future():
    assert not _svalid(_snap(solved_ago=-timedelta(minutes=1)))


def test_snapshot_not_covering_now():
    # 2 quarters from an anchor 40 minutes ago end 10 minutes ago.
    snap = _snap(anchor=NOW - timedelta(minutes=40), n=2, solved_at=NOW)
    assert not _svalid(snap)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda s: s.pop("battery_kwh"),
        lambda s: s.update(battery_kwh=[]),
        lambda s: s.update(grid_kwh=[0.1]),
        lambda s: s.update(battery_kwh="abc"),
        lambda s: s.update(battery_kwh=[0.1, "x", 0.2, 0.2, 0.2, 0.2]),
        lambda s: s.update(battery_kwh=[True] * 6),
        lambda s: s.update(battery_kwh=[float("nan")] * 6),
        lambda s: s.update(solved_at="garbage"),
        lambda s: s.update(plan_anchor=12),
        lambda s: s.update(plan_anchor="2027-01-05T09:00:00"),
    ],
)
def test_snapshot_malformed_or_wrong_types(mutate):
    snap = _snap()
    mutate(snap)
    assert not _svalid(snap)


@pytest.mark.parametrize("raw", [None, "x", 5, [], {}, object()])
def test_snapshot_non_mapping_or_empty_is_invalid(raw):
    assert not _svalid(raw)


def test_snapshot_bad_soc_is_invalid():
    snap = _snap()
    assert not _svalid(snap, soc_kwh=float("nan"))
    assert not _svalid(snap, soc_kwh=-1.0)
    assert not _svalid(snap, soc_kwh="3")


def test_old_marker_only_data_is_invalid_and_never_raises():
    assert not _svalid(_marker())
    assert not _svalid({"last_ok_at": "bad"})


def test_plan_snapshot_max_age_equals_lp_stale_minutes():
    from custom_components.alpha_ems_manager import const, ems_runner

    assert const.PLAN_SNAPSHOT_MAX_AGE_MINUTES == 30
    assert const.PLAN_SNAPSHOT_MAX_AGE_MINUTES == ems_runner.LP_STALE_MINUTES
