"""Restart burst: a fresh recovery stamp restores the ok streak (issue #2804).

Synthetic scenarios over the real live steering hook (no HA, no network). The
stamp never releases steering by itself: the gate guards are still evaluated
live and a failed solve resets the streak.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.planner.fallback import (
    RECOVERY_CYCLES,
    FallbackChain,
)
from custom_components.alpha_ems_manager.ems.planner.restart_marker import (
    recovery_streak_valid,
)
from custom_components.alpha_ems_manager.ems_runner import LP_STALE_MINUTES
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401
from tests.test_ems_live_steering import NOW, RESERVE_STATES
from tests.test_restart_scenarios import (
    FAILED,
    OK,
    QUARTER,
    FakeStore,
    _guard_mutation,
    run_rounds,
)

pytestmark = pytest.mark.usefixtures("confirmed_tariffs")


class RecoveryStore(FakeStore):
    """Keeps the recovery record between starts, like the real one document."""

    def __init__(self) -> None:
        super().__init__(None)
        self.recovery = None

    async def async_load_recovery(self):
        return None if self.recovery is None else dict(self.recovery)

    async def async_save_recovery(self, record) -> None:
        self.recovery = None if record is None else dict(record)


def _burst(store, outcome_lists, state, gap=timedelta(minutes=1), start=NOW, **kw):
    runs = []
    for outcomes in outcome_lists:
        run = run_rounds(store, outcomes, state=state, start=start, **kw)
        runs.append(run)
        start = run.end + gap
    return runs


@pytest.mark.parametrize("state", RESERVE_STATES)
def test_burst_of_restarts_releases_after_the_first_ok_solve_after_the_last(state):
    store = RecoveryStore()
    runs = _burst(store, [[OK]] * 4, state)
    # Each restart adds one ok solve to the restored streak: 1, 2, then 3.
    assert [r.steered for r in runs] == [[False], [False], [True], [True]]
    assert runs[2].live.chain.ok_streak == RECOVERY_CYCLES
    assert store.recovery is None  # recovery closed once the chain is back at ok


@pytest.mark.parametrize("state", RESERVE_STATES)
def test_a_restored_streak_never_releases_without_a_live_ok_solve(state):
    store = RecoveryStore()
    _burst(store, [[OK], [OK]], state)
    assert store.recovery["ok_streak"] == 2
    start = NOW + 4 * QUARTER - QUARTER
    # The next start has only plan-less rounds: nothing steers.
    run = run_rounds(store, [None, None], state=state, start=NOW + timedelta(minutes=5))
    assert run.steered == [False, False]
    assert run.live.chain.ok_streak == RECOVERY_CYCLES - 1
    assert start  # keep the clock explicit


@pytest.mark.parametrize("state", RESERVE_STATES)
def test_a_failed_solve_resets_the_streak_and_the_stamp(state):
    store = RecoveryStore()
    _burst(store, [[OK], [OK]], state)
    run = run_rounds(store, [FAILED], state=state, start=NOW + timedelta(minutes=5))
    assert run.steered == [False] and run.live.chain.ok_streak == 0
    assert store.recovery["ok_streak"] == 0  # written at once, not throttled
    later = _burst(store, [[OK], [OK]], state, start=NOW + timedelta(minutes=8))
    assert [r.steered for r in later] == [[False], [False]]


@pytest.mark.parametrize("state", RESERVE_STATES)
@pytest.mark.parametrize("guard", ["reserve_floor", "tariff_confirmed", "inputs_fresh"])
def test_a_failing_guard_still_blocks_with_a_restored_streak(guard, state):
    store = RecoveryStore()
    _burst(store, [[OK], [OK]], state)
    run = run_rounds(
        store,
        [OK, OK],
        state=state,
        start=NOW + timedelta(minutes=5),
        mutate=_guard_mutation(guard),
    )
    assert run.steered == [False, False]
    assert run.live.gate_pending and getattr(run.live.gate, guard) is False


@pytest.mark.parametrize("state", RESERVE_STATES)
def test_a_stamp_older_than_lp_stale_minutes_is_ignored(state):
    store = RecoveryStore()
    _burst(store, [[OK], [OK]], state)
    late = NOW + timedelta(minutes=LP_STALE_MINUTES + 10)
    run = run_rounds(store, [OK], state=state, start=late)
    # Cold start as before: the streak starts again from this one solve.
    assert run.steered == [False] and run.live.chain.ok_streak == 1


def test_recovery_streak_valid_edges():
    ok = {"ok_streak": 2, "streak_at": NOW.isoformat()}
    age = timedelta(minutes=LP_STALE_MINUTES)
    assert recovery_streak_valid(ok, NOW + age, age) == 2
    assert recovery_streak_valid(ok, NOW + age + timedelta(seconds=1), age) == 0
    assert recovery_streak_valid(ok, NOW - timedelta(seconds=1), age) == 0
    capped = {"ok_streak": 9, "streak_at": NOW.isoformat()}
    assert recovery_streak_valid(capped, NOW, age) == RECOVERY_CYCLES - 1
    naive = {"ok_streak": 2, "streak_at": datetime(2026, 1, 1).isoformat()}
    for bad in (
        None,
        {},
        {"ok_streak": 2},
        {"ok_streak": True, "streak_at": NOW.isoformat()},
        {"ok_streak": -1, "streak_at": NOW.isoformat()},
        {"ok_streak": 2, "streak_at": "garbage"},
        naive,
    ):
        assert recovery_streak_valid(bad, NOW, age) == 0


def test_chain_restores_a_streak_only_with_an_open_recovery():
    started = NOW
    chain = FallbackChain(cycle_minutes=15, resumed=False, recovery_started_at=started,
                          restored_streak=2)  # fmt: skip
    assert chain.ok_streak == 2
    assert FallbackChain(resumed=False, restored_streak=2).ok_streak == 0
    capped = FallbackChain(
        resumed=False, recovery_started_at=started, restored_streak=7
    )
    assert capped.ok_streak == RECOVERY_CYCLES - 1
