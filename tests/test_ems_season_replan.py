"""Season-triggered replan of the shadow runner (fake clock, synthetic decisions)."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.emergency_reserve.risk import RiskConfig
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import RiskLevel
from custom_components.alpha_ems_manager.ems.planner import loop as loop_mod
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerLoop

from .test_ems_shadow_comparisons import _lp_solver
from .test_ems_shadow_runner import NOW, _coordinator, _view

CYCLE = timedelta(minutes=ems_runner.PLAN_CYCLE_MINUTES)
N, W = RiskLevel.NORMAL, RiskLevel.WINTER
STATES = ["off", "on_not_raised", "on_raised"]


@pytest.fixture(autouse=True)
def _only_season_events(monkeypatch):
    """Price, SoC and forecast events would also replan; isolate the season."""
    monkeypatch.setattr(loop_mod, "_detect_events", lambda last, inputs: [])


class Rig:
    """A runner whose reserve decision and solve count the test controls."""

    def __init__(self, state: str) -> None:
        self.state = state
        self.season = N
        self.solves = 0
        self.coord = _coordinator(self._solve)
        runner = self.coord.ems_shadow
        runner.loop = PlannerLoop(self._solve, 10.0, lambda: 0.0, lambda: True)
        runner._emergency.async_prepare = self._prepare
        runner._emergency.async_finish = self._finish
        self.step = 0

    def _solve(self, problem, limit):
        self.solves += 1
        return _lp_solver(problem, limit)

    async def _finish(self, *args):
        return None

    async def _prepare(self, coordinator, options, now, inputs):
        if self.state == "off":
            coordinator.emergency_reserve = None
        else:
            floor = 0.5 if self.state == "on_raised" else 0.1
            coordinator.emergency_reserve = SimpleNamespace(
                enabled=True,
                floor_frac_per_step=(floor,),
                current_season=self.season,
            )
        return inputs

    def run(self, season, at=None):
        """One round at ``NOW + n * cycle`` (or ``at``); returns the solves it ran."""
        self.season = season
        now = at if at is not None else NOW + self.step * CYCLE
        self.step += 1
        before = self.solves
        asyncio.run(self.coord.ems_shadow.async_run(self.coord, now, _view()))
        return self.solves - before


def _same_slot(rig, season, minutes):
    """A round inside the quarter of the first one, past the 60 s debounce."""
    return rig.run(season, at=NOW + timedelta(minutes=minutes))


@pytest.mark.parametrize("state", STATES)
def test_season_change_replans_once_between_rounds(state):
    rig = Rig(state)
    assert _same_slot(rig, N, 0) == 1  # first plan
    assert _same_slot(rig, N, 2) == 0
    solved = _same_slot(rig, W, 4)
    if state == "off":
        assert solved == 0
        assert rig.coord.ems_shadow.last_trigger != "season"
        return
    assert solved == 1
    assert rig.coord.ems_shadow.last_trigger == "season"
    assert rig.coord.ems_shadow.last_solved_at is not None
    # The new plan carries the new season: no further solve for the same level.
    assert _same_slot(rig, W, 6) == 0


@pytest.mark.parametrize("state", STATES)
def test_no_season_change_no_extra_solve(state):
    rig = Rig(state)
    assert _same_slot(rig, N, 0) == 1
    for minutes in (2, 4, 6):
        assert _same_slot(rig, N, minutes) == 0


@pytest.mark.parametrize("state", STATES)
def test_oscillation_gives_at_most_one_replan_per_dwell(state):
    rig = Rig(state)
    dwell = RiskConfig().min_dwell
    assert _same_slot(rig, N, 0) == 1
    # Flip every minute inside one quarter (well under the dwell).
    season_solves = 0
    for i in range(1, 7):
        season_solves += _same_slot(rig, W if i % 2 else N, i)
    assert season_solves <= (1 if state != "off" else 0)
    # Quarter rounds solve anyway; a season-triggered one never repeats in dwell.
    triggers = []
    t = NOW + timedelta(minutes=15)
    season = W
    while t - NOW < dwell:
        rig.season = season
        asyncio.run(rig.coord.ems_shadow.async_run(rig.coord, t, _view()))
        triggers.append(rig.coord.ems_shadow.last_trigger)
        season = N if season is W else W
        t += timedelta(minutes=16)
    assert "season" not in triggers
    # After the dwell a new change replans again (inside a quarter of its own).
    later = NOW + dwell + timedelta(minutes=16)
    assert rig.run(N, at=later) == 1  # quarter round, season settled on normal
    solved = rig.run(W, at=later + timedelta(minutes=2))
    assert solved == (1 if state != "off" else 0)


@pytest.mark.parametrize("state", STATES)
def test_held_plan_is_kept_and_nothing_is_discarded(state):
    rig = Rig(state)
    discarded = []
    rig.coord.ems_live = SimpleNamespace(discard_plan=lambda: discarded.append(1))
    _same_slot(rig, N, 0)
    runner = rig.coord.ems_shadow
    plan_view = runner.last_plan_view
    outcome = runner.last_outcome
    _same_slot(rig, W, 4)
    assert discarded == []
    assert plan_view is not None
    assert runner.last_outcome is not None and runner.last_outcome is not outcome


def test_a_failed_solve_keeps_the_old_season_so_the_change_is_retried():
    rig = Rig("on_raised")
    _same_slot(rig, N, 0)
    ok = rig._solve

    def boom(problem, limit):
        raise RuntimeError("x")

    rig.coord.ems_shadow.loop._solve_fn = boom
    assert rig.run(W, at=NOW + timedelta(minutes=4)) == 0
    assert rig.coord.ems_shadow._solved_season is N
    rig.coord.ems_shadow.loop._solve_fn = ok
    assert rig.run(W, at=NOW + timedelta(minutes=6)) == 1
    assert rig.coord.ems_shadow._solved_season is W


class _Timers:
    """Stands in for ``async_call_later``: records what is scheduled."""

    def __init__(self) -> None:
        self.pending: list[tuple[float, object]] = []
        self.cancelled = 0

    def __call__(self, hass, delay, action):
        item = (delay, action)
        self.pending.append(item)

        def cancel():
            self.cancelled += 1
            self.pending.remove(item)

        return cancel


def _debounced_rig(monkeypatch):
    """A rig where every round after the first sees a price event."""
    timers = _Timers()
    monkeypatch.setattr(ems_runner, "async_call_later", timers)
    monkeypatch.setattr(
        loop_mod,
        "_detect_events",
        lambda last, inputs: [] if last is None else ["price_set"],
    )
    return Rig("off"), timers


def test_debounced_event_schedules_exactly_one_retry(monkeypatch):
    rig, timers = _debounced_rig(monkeypatch)
    assert rig.run(N, at=NOW) == 1
    assert rig.run(N, at=NOW + timedelta(seconds=20)) == 0
    assert [round(d) for d, _ in timers.pending] == [40]
    # Repeated events while the retry is pending queue no second one.
    assert rig.run(N, at=NOW + timedelta(seconds=30)) == 0
    assert len(timers.pending) == 1
    # The timer fires: marker cleared, one normal refresh runs.
    refreshed = []

    async def refresh():
        refreshed.append(1)

    rig.coord.async_refresh = refresh
    _, action = timers.pending.pop()
    asyncio.run(action(None))
    assert refreshed == [1]
    assert rig.coord.ems_shadow._retry_unsub is None
    # After firing, a new debounced event may schedule again.
    assert rig.run(N, at=NOW + timedelta(seconds=70)) == 1
    assert rig.run(N, at=NOW + timedelta(seconds=80)) == 0
    assert len(timers.pending) == 1


def test_pending_retry_is_cancelled_on_shutdown(monkeypatch):
    rig, timers = _debounced_rig(monkeypatch)
    rig.run(N, at=NOW)
    rig.run(N, at=NOW + timedelta(seconds=20))
    assert len(timers.pending) == 1
    rig.coord.ems_shadow.cancel_retry()
    assert timers.pending == [] and timers.cancelled == 1
    rig.coord.ems_shadow.cancel_retry()  # idempotent
    assert timers.cancelled == 1


def test_coordinator_registers_the_retry_cancel_on_unload():
    import inspect

    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    src = inspect.getsource(AlphaEmsCoordinator)
    assert "self.entry.async_on_unload(self.ems_shadow.cancel_retry)" in src
