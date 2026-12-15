"""Synthetic restart scenarios: planning works after install, restart and update.

One harness runs N rounds of the live steering hook against a scripted store,
a scripted outcome per round and a fixed injected clock. Every value is
synthetic: neutral kWh numbers, no installation data, no real timings.
"""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome
from custom_components.alpha_ems_manager.ems.planner.restart_marker import (
    build_marker,
    options_hash,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401
from tests.test_ems_live_steering import (
    CHARGING,
    NOW,
    RESERVE_STATES,
    UNCONFIRMED,
    _gate_coord,
    _snapshot,
)

pytestmark = pytest.mark.usefixtures("confirmed_tariffs")

QUARTER = timedelta(minutes=15)
FAILED = PlannerOutcome(None, "timeout", 1.0, "quarter")
OK = CHARGING
RECOVERY_ROUNDS = ems_runner.RECOVERY_CYCLES
#: A stored plan whose marker the next start still honours.
WARM_AGE = timedelta(minutes=5)


class FakeStore:
    """Stateful stand-in for the restart store: saves are visible to the next start."""

    def __init__(self, raw: Any = None) -> None:
        self.raw = raw
        self.plan_saves = 0
        self.marker_saves = 0

    async def async_load(self) -> Any:
        return self.raw

    async def async_save_plan(self, data: Any) -> None:
        self.raw = dict(data)
        self.plan_saves += 1

    async def async_save_marker(self, data: Any) -> None:
        self.raw = dict(data)
        self.marker_saves += 1

    async def async_load_recovery(self) -> Any:
        return None

    def __getattr__(self, name: str) -> AsyncMock:
        if name.startswith("async_"):
            return AsyncMock(return_value=None)
        raise AttributeError(name)


@dataclass
class Round:
    targets: tuple
    source: str
    reason: str | None
    own_mode: bool
    raised: frozenset


@dataclass
class Run:
    coord: Any
    store: FakeStore
    rounds: list[Round]
    end: datetime

    @property
    def live(self):
        return self.coord.ems_live

    @property
    def steered(self) -> list[bool]:
        return [bool(r.targets) for r in self.rounds]


def _snapshot_for(coord, age=WARM_AGE, **kw):
    return _snapshot(solved_ago=age, coord=coord, **kw)


def run_rounds(
    store: FakeStore,
    outcomes,
    *,
    state: str = "off",
    release: str = "1.0.0",
    start: datetime = NOW,
    mutate=None,
    soc_kwh: float = 9.0,
) -> Run:
    """One start of the integration: a new coordinator over the (kept) store.

    Round ``i`` runs at ``start + i`` quarters with ``outcomes[i]`` as the
    planner result. ``store.raw`` may be a callable taking the coordinator.
    """
    coord = _gate_coord()
    coord._restart_armed = False
    # Above every floor by default: a SoC below the floor starts a reserve
    # recovery in own mode at once (#2252) and that steers before the streak.
    coord.ems_shadow.measured_soc_kwh = soc_kwh
    floors = {"off": 20.0, "on_not_raised": 20.0, "on_raised": 40.0}
    coord.data = {
        "battery_plan": SimpleNamespace(
            state=SimpleNamespace(
                limits=SimpleNamespace(energy_for_soc=lambda p: p / 10.0)
            ),
            reserve=SimpleNamespace(rounded_write_floor_percent=floors[state]),
        )
    }
    if state != "off":
        coord.entry.options["emergency_reserve_enabled"] = True
        coord.ems_shadow._emergency = SimpleNamespace(reserve_source="fresh")
    if mutate is not None:
        mutate(coord)
    if callable(store.raw):
        store.raw = store.raw(coord)
    rounds: list[Round] = []
    with ExitStack() as stack:
        stack.enter_context(
            patch(
                "custom_components.alpha_ems_manager.ems_runtime.shadow.RestartMarkerStore",
                return_value=store,
            )
        )
        stack.enter_context(
            patch(
                "homeassistant.loader.async_get_integration",
                AsyncMock(return_value=SimpleNamespace(version=release)),
            )
        )
        stack.enter_context(
            patch(
                "custom_components.alpha_ems_manager.ems_runtime.shadow.resolve_supplier",
                return_value=None,
            )
        )
        stack.enter_context(
            patch(
                "custom_components.alpha_ems_manager.ems_runtime.shadow.emergency_enabled",
                return_value=state != "off",
            )
        )
        for i, outcome in enumerate(outcomes):
            coord.ems_shadow.async_run = AsyncMock(return_value=outcome)
            out = asyncio.run(
                coord._async_live_targets(start + i * QUARTER, MagicMock())
            )
            live = coord.ems_live
            # The hook itself feeds the fallback notices; read the result.
            notices = coord.ems_fallback_notices
            rounds.append(
                Round(
                    out, live.source, live.reason, live.own_mode_active,
                    frozenset(notices.raised),
                )
            )  # fmt: skip
    return Run(coord, store, rounds, start + (len(rounds) - 1) * QUARTER)


def _marker_only(coord, age=WARM_AGE, release="1.0.0"):
    return build_marker(NOW - age, release, options_hash(coord.entry.options), None)


def _floor(state: str) -> float:
    return 4.0 if state == "on_raised" else 2.0


# --- cold start -----------------------------------------------------------


@pytest.mark.parametrize("state", RESERVE_STATES)
def test_cold_start_steers_after_the_third_ok_solve_and_writes_a_snapshot(state):
    run = run_rounds(FakeStore(None), [OK] * 4, state=state)
    assert run.steered == [False, False, True, True]
    assert [r.reason for r in run.rounds[:2]] == ["lp_recovering"] * 2
    assert run.live.restart_source == "cold" and not run.live.gate_pending
    assert run.rounds[2].targets[0]["reserve_floor_kwh"] == _floor(state)
    assert run.store.plan_saves >= 1
    assert run.store.raw["plan_schema_version"] == 1
    assert all(not r.raised for r in run.rounds)  # an expected cold start is quiet


@pytest.mark.parametrize("state", RESERVE_STATES)
def test_cold_start_with_a_missing_plan_first_round_builds_no_target(state):
    run = run_rounds(FakeStore(None), [None, OK, OK, OK], state=state)
    assert run.steered == [False, False, False, True]
    assert run.rounds[0].reason == "lp_missing"


# --- warm restart ---------------------------------------------------------


@pytest.mark.parametrize("state", RESERVE_STATES)
def test_warm_restart_steers_at_the_first_ok_round_without_repair_issue(state):
    run = run_rounds(FakeStore(_snapshot_for), [None, OK, OK], state=state)
    assert run.steered == [True, True, True]
    assert run.live.restart_source == "plan"
    assert run.rounds[0].targets[0]["reserve_floor_kwh"] == _floor(state)
    assert all(not r.raised for r in run.rounds)
    assert run.live.gate is not None and run.live.gate.passed


@pytest.mark.parametrize("state", RESERVE_STATES)
def test_warm_restart_steers_through_a_failed_solve_until_the_plan_expires(state):
    # Solved 5 minutes before the first round: valid for 25 more minutes.
    run = run_rounds(FakeStore(_snapshot_for), [None, FAILED, FAILED], state=state)
    assert run.steered == [True, True, False]
    assert run.rounds[2].reason == "lp_timeout"


@pytest.mark.parametrize("state", RESERVE_STATES)
def test_warm_restart_without_any_plan_for_a_long_time_stays_quiet_then_raises(state):
    # A stored plan is honoured only while valid: once it expires with no
    # solve, the start degrades to a cold start whose stall raises the notice.
    rounds = [None] * (ems_runner.RECOVERY_STALL_CYCLES + 4)
    run = run_rounds(FakeStore(_snapshot_for), rounds, state=state)
    assert run.steered[0] is True
    assert run.steered[-1] is False
    assert run.rounds[-1].raised  # a stall is news


# --- invalid stored plan ----------------------------------------------------


def _edit(**changes):
    def build(coord):
        raw = _snapshot_for(coord)
        for key, value in changes.items():
            if value is _DROP:
                raw.pop(key, None)
            else:
                raw[key] = value
        return raw

    return build


_DROP = object()
_FUTURE = (NOW + timedelta(hours=1)).isoformat()
_NAIVE = NOW.replace(tzinfo=None).isoformat()
_PAST = (NOW - timedelta(hours=3)).isoformat()

#: One stored plan per invalidation reason of ``plan_snapshot_valid``.
INVALID_PLANS = {
    "schema_version": _edit(plan_schema_version=99),
    "release": _edit(release_version="0.0.1"),
    "options_hash": _edit(options_hash="changed"),
    "profile_version": _edit(profile_version=7),
    "solved_too_old": lambda c: _snapshot_for(c, age=timedelta(minutes=45)),
    "solved_in_future": _edit(solved_at=_FUTURE),
    "anchor_in_future": _edit(plan_anchor=_FUTURE),
    "plan_expired": _edit(plan_anchor=_PAST),
    "naive_timestamp": _edit(solved_at=_NAIVE),
    "unparsable_timestamp": _edit(solved_at="not-a-time"),
    "empty_plan": _edit(battery_kwh=[], grid_kwh=[]),
    "length_mismatch": _edit(grid_kwh=[0.0]),
    "non_finite_value": _edit(battery_kwh=[float("nan")] * 6),
    "non_numeric_value": _edit(battery_kwh=["x"] * 6),
    "bool_value": _edit(battery_kwh=[True] * 6),
    "missing_plan_key": _edit(battery_kwh=_DROP),
}


#: The reasons that also invalidate the marker keys (the rest is plan-only;
#: a release change keeps the marker valid but never restores the plan).
MARKER_INVALID = {"options_hash", "profile_version", "solved_too_old"}


@pytest.mark.parametrize("state", RESERVE_STATES)
@pytest.mark.parametrize("reason", sorted(INVALID_PLANS))
def test_invalid_stored_plan_is_a_cold_start_without_error(reason, state):
    run = run_rounds(FakeStore(INVALID_PLANS[reason]), [None, OK, OK, OK], state=state)
    # An invalid plan is never restored. A marker that is still valid keeps
    # today's behaviour (first ok solve steers); otherwise it is a cold start.
    if reason in MARKER_INVALID:
        assert run.steered == [False, False, False, True]
        assert run.live.restart_source == "cold"
    else:
        assert run.steered == [False, True, True, True]
        assert run.live.restart_source == "marker"
    assert run.live._restored is None
    assert run.rounds[0].reason == "lp_missing"
    assert all(not r.raised for r in run.rounds)


@pytest.mark.parametrize("raw", ["junk", 5, [], {}], ids=type)
def test_unusable_store_content_is_a_cold_start(raw):
    run = run_rounds(FakeStore(raw), [None, OK, OK, OK])
    assert run.steered == [False, False, False, True]


def test_a_failing_store_load_is_a_cold_start():
    class Broken(FakeStore):
        async def async_load(self):
            raise OSError("synthetic")

    run = run_rounds(Broken(None), [OK, OK, OK])
    assert run.steered == [False, False, True]


# --- the four guards --------------------------------------------------------


def _guard_mutation(guard: str):
    def mutate(coord):
        if guard == "reserve_floor":
            coord.data = {}
        elif guard == "tariff_confirmed":
            coord.ems_shadow.tariff_assessment = UNCONFIRMED
            coord.ems_shadow.measured_soc_kwh = 5.0
        elif guard == "inputs_fresh":
            coord.ems_shadow.input_guard = ems_runner.InputGuard(
                prices_updated_at=NOW - timedelta(days=30)
            )
        else:
            coord.ems_shadow.measured_soc_kwh = 5.0

    return mutate


@pytest.mark.parametrize("state", RESERVE_STATES)
@pytest.mark.parametrize(
    "guard", ["reserve_floor", "tariff_confirmed", "inputs_fresh", "purchase_class_ok"]
)
def test_a_failing_guard_holds_a_warm_restart_and_later_cold_ok_rounds(guard, state):
    battery = [0.0, 0.1, 0.0, 0.0, 0.0, 0.0] if guard == "purchase_class_ok" else None
    store = FakeStore(lambda c: _snapshot_for(c, battery=battery))
    # A fresh plan of a later round may pass the purchase class guard on its
    # own (it charges more than the stored one), so that guard has one round.
    outcomes = [None] if guard == "purchase_class_ok" else [None, OK]
    run = run_rounds(store, outcomes, state=state, mutate=_guard_mutation(guard))
    assert run.steered == [False] * len(outcomes)
    assert run.live.gate_pending and run.live.own_mode_active
    assert getattr(run.live.gate, guard) is False


# --- upgrade from the beta.63/64 data ----------------------------------------


@pytest.mark.parametrize("state", RESERVE_STATES)
@pytest.mark.parametrize("content", ["none", "marker_only"])
def test_upgrade_from_older_data_is_a_cold_start_without_error(content, state):
    store = FakeStore(None if content == "none" else _marker_only)
    run = run_rounds(store, [None, OK, OK, OK], state=state)
    # Marker-only data keeps today's behaviour: the first ok solve steers.
    expected = (
        [False, False, False, True] if content == "none" else [False, True, True, True]
    )
    assert run.steered == expected
    assert run.rounds[0].reason == "lp_missing"
    assert run.live._restored is None
    assert all(not r.raised for r in run.rounds)
    assert run.live.restart_source == ("marker" if content == "marker_only" else "cold")


# --- HA core update versus integration update -------------------------------


@pytest.mark.parametrize("state", RESERVE_STATES)
def test_ha_core_update_with_the_same_release_honours_the_stored_plan(state):
    run = run_rounds(FakeStore(_snapshot_for), [None, OK], state=state, release="1.0.0")
    assert run.steered == [True, True] and run.live.restart_source == "plan"


@pytest.mark.parametrize("state", RESERVE_STATES)
def test_integration_update_keeps_the_marker_but_restores_no_plan(state):
    run = run_rounds(
        FakeStore(_snapshot_for), [None, OK, OK, OK], state=state, release="1.0.1"
    )
    # The marker survives the upgrade; the plan from the older release is not
    # restored, so the first round has no plan and the first ok solve steers.
    assert run.live._restored is None
    assert run.live.restart_source == "marker"
    assert run.steered == [False, True, True, True]
    assert run.rounds[0].reason == "lp_missing"
    assert all(not r.raised for r in run.rounds)


# --- repeated restarts ------------------------------------------------------


@pytest.mark.parametrize("state", RESERVE_STATES)
def test_restarts_within_one_quarter_stay_warm_after_the_lp_steered(state):
    store = FakeStore(None)
    run = run_rounds(store, [OK] * 3, state=state)
    assert run.steered == [False, False, True]
    for _ in range(3):  # three restarts, each a minute after the last solve
        run = run_rounds(
            store, [None, OK], state=state, start=run.end + timedelta(minutes=1)
        )
        assert run.steered == [True, True]
        assert run.live.restart_source == "plan"


@pytest.mark.parametrize("state", RESERVE_STATES)
def test_cold_restarts_that_never_steered_build_the_streak(state):
    # Nothing was stored (the LP never steered): every restart is cold, and its
    # leading None round does not reset the streak it builds from ok solves.
    store = FakeStore(None)
    start = NOW
    for _ in range(3):
        run = run_rounds(store, [None, OK], state=state, start=start)
        assert run.steered == [False, False] and run.live.restart_source == "cold"
        start = run.end + timedelta(minutes=1)
    assert store.raw is None
    run = run_rounds(store, [None, OK, OK, OK], state=state, start=start)
    assert run.steered == [False, False, False, True]


@pytest.mark.parametrize("state", RESERVE_STATES)
def test_leading_none_rounds_are_neutral_for_the_ok_streak(state):
    run = run_rounds(FakeStore(None), [None, None, None, OK, OK, OK], state=state)
    assert run.steered == [False, False, False, False, False, True]
    assert run.live.reason == "lp_ok"


@pytest.mark.parametrize("state", RESERVE_STATES)
@pytest.mark.parametrize("breaker", [None, FAILED], ids=["none", "failed"])
def test_a_missing_or_failed_round_after_a_solve_resets_the_streak(state, breaker):
    run = run_rounds(FakeStore(None), [OK, OK, breaker, OK, OK, OK], state=state)
    assert run.steered == [False] * 5 + [True]


# --- repair notice window (lp_missing) --------------------------------------


@pytest.mark.parametrize("state", RESERVE_STATES)
def test_lp_missing_raises_the_notice_only_at_the_stall_window(state):
    n = ems_runner.RECOVERY_STALL_CYCLES
    run = run_rounds(FakeStore(None), [None] * (n + 1), state=state)
    assert [bool(r.raised) for r in run.rounds[: n - 1]] == [False] * (n - 1)
    assert all(r.reason == "lp_missing" for r in run.rounds)
    assert run.rounds[n - 1].raised == {"lp_missing"}


@pytest.mark.parametrize("state", RESERVE_STATES)
def test_the_notice_clears_after_the_lp_steered_again(state):
    n = ems_runner.RECOVERY_STALL_CYCLES
    outcomes = [None] * n + [OK] * (RECOVERY_ROUNDS + ems_runner.NOTICE_CLEAR_CYCLES)
    run = run_rounds(FakeStore(None), outcomes, state=state)
    assert run.rounds[n - 1].raised
    assert not run.rounds[-1].raised and run.steered[-1]
