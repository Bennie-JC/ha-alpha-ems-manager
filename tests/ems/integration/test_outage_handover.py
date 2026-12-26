"""Outage handover, recovery with a fresh plan and shadow mode (invented data).

Drives the real runner entry points (``live_targets``, ``ShadowRunner`` suspension,
``lp_suspended_now``) together with the outage gate and an executor that records
every write in one shared log, so "who wrote" is observable. The solver, the live
selector and Home Assistant are replaced by small stand-ins.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager.ems.outage import const as outage_const
from custom_components.alpha_ems_manager.ems.outage.actuators import (
    ActionResult,
    ApprovedAction,
    DryRunExecutor,
)
from custom_components.alpha_ems_manager.ems.outage.gate import (
    ActuationGate,
    CandidateAction,
    GateState,
)
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerInputs
from custom_components.alpha_ems_manager.ems_runner import (
    ShadowRunner,
    lp_suspended_now,
)
from custom_components.alpha_ems_manager.ems_runtime import shadow as shadow_mod
from custom_components.alpha_ems_manager.ems_runtime.shadow import live_targets

from .conftest import requires_solver

BATTERY = "synthetic-battery"


def at(hour: int, minute: int) -> datetime:
    return datetime(2026, 1, 5, hour, minute, tzinfo=UTC)


class WriteLog:
    """Every write of either writer, in order: (writer, target, detail)."""

    def __init__(self) -> None:
        self.entries: list[tuple[str, str, str]] = []

    def by(self, writer: str) -> list[tuple[str, str, str]]:
        return [e for e in self.entries if e[0] == writer]


class LoggingExecutor(DryRunExecutor):
    """Outage executor that also records into the shared log."""

    def __init__(self, log: WriteLog) -> None:
        super().__init__()
        self._log = log

    def apply(self, action: ApprovedAction) -> ActionResult:
        self._log.entries.append(("outage", action.target_id, action.action))
        return super().apply(action)


class RecordingShadow(ShadowRunner):
    """Real suspension logic and planner loop; the solve is a counter."""

    def __init__(self) -> None:
        super().__init__()
        self.solves: list[datetime] = []

    def attach(self) -> None:
        from custom_components.alpha_ems_manager.ems.planner.loop import PlannerLoop

        self.loop = PlannerLoop(self._solve, 10.0)

    def _solve(self, _problem, _limit):
        return object()

    async def async_run(self, coordinator, now, view):
        self.sync_suspension(coordinator)
        inputs = PlannerInputs(
            problem=object(),  # type: ignore[arg-type]
            soc_kwh=5.0,
            expected_soc_kwh=None,
            price_set_id="prices-1",
            forecast_stamp=at(0, 0),
        )
        outcome = self.loop.step(now, inputs)
        if outcome.status == "ok":
            self.solves.append(now)
            self.last_outcome = outcome
            self.last_trigger = outcome.trigger
        return self.last_outcome


class StubLive:
    """Stand-in for the live selector: one target per freshly solved plan."""

    commanded_battery_kw = 0.0
    skipped_modelled_quarters = 0

    def __init__(self) -> None:
        self.discards = 0
        self.armed: bool | None = None

    def arm_restart(
        self,
        valid: bool,
        recovery: object = None,
        marker_present: bool = False,
        restored_streak: int = 0,
        marker_invalid_reason: str | None = None,
    ) -> None:
        self.armed = valid

    def discard_plan(self) -> None:
        self.discards += 1

    def select(self, _steering, outcome, now, **_kwargs):
        if outcome is None or outcome.status != "ok":
            return ()
        return ({"plan_id": f"lp-{outcome.solved_at.isoformat()}"},)


@dataclass
class World:
    coord: SimpleNamespace
    log: WriteLog
    executor: LoggingExecutor
    plan_ids: list[str]


def build_world(*, auto: bool) -> World:
    shadow = RecordingShadow()
    shadow.attach()
    coord = SimpleNamespace(
        entry=SimpleNamespace(
            data={},
            options={"outage_automatic_control": auto, "steering": "ems_lp"},
        ),
        outage_approval={
            "simulation_approved": True,
            "shadow_days": [f"2026-12-0{d}" for d in range(1, 8)],
        },
        outage_shadow=SimpleNamespace(summary=SimpleNamespace(cycles=3)),
        data={},
        config=SimpleNamespace(battery_capacity_kwh=10.0, battery_min_soc_percent=10),
        ems_shadow=shadow,
        ems_live=StubLive(),
        _execution_revisions={},
        _lp_ran_this_refresh=False,
        _sync_fallback_issues=lambda _steering: None,
    )
    shadow.plan_execution = SimpleNamespace(command=lambda *_a: None)
    log = WriteLog()
    return World(coord, log, LoggingExecutor(log), [])


def set_outage_state(world: World, state: str) -> None:
    world.coord.data = {"outage": {"state": state}}


async def lp_cycle(world: World, now: datetime) -> tuple[dict, ...]:
    """One LP refresh; every published target is an LP-originated write."""
    shadow = world.coord.ems_shadow

    async def run(coordinator, when, view):
        outcome = await RecordingShadow.async_run(shadow, coordinator, when, view)
        if outcome is not None and outcome.status == "ok":
            # Observable plan stamp: the time of the solve that made the plan.
            object.__setattr__(outcome, "solved_at", shadow.solves[-1])
        return outcome

    with (
        patch.object(shadow, "async_run", run),
        patch.object(shadow_mod, "apply_strategy"),
    ):
        targets = await live_targets(world.coord, now, None)
    # The stub must follow the real arm_restart call: a signature drift would be
    # swallowed by the guard in _arm_restart and leave this unset.
    assert world.coord.ems_live.armed is not None
    for target in targets:
        world.log.entries.append(("lp", BATTERY, target["plan_id"]))
        world.plan_ids.append(target["plan_id"])
    return targets


@pytest.fixture(autouse=True)
def _executor_wired(monkeypatch: pytest.MonkeyPatch) -> None:
    """Suspension assertions assume an outage executor is wired."""
    monkeypatch.setattr(outage_const, "OUTAGE_EXECUTOR_WIRED", True)


def outage_manager_cycle(world: World) -> None:
    """The outage manager proposes one battery action and the gate decides."""
    state = world.coord.data.get("outage", {}).get("state")
    gate_state = GateState(
        auto_control=lp_suspended_now(world.coord)
        or world.coord.entry.options["outage_automatic_control"],
        outage_confirmed=state == "confirmed",
        selected_devices=frozenset({BATTERY}),
    )
    decision = ActuationGate().authorize(
        CandidateAction(BATTERY, "discharge", 1.0, "outage_hold"), gate_state
    )
    if decision.allowed and decision.approved is not None:
        world.executor.apply(decision.approved)


@requires_solver
async def test_confirmed_outage_only_outage_manager_writes() -> None:
    world = build_world(auto=True)
    set_outage_state(world, "normal")
    assert await lp_cycle(world, at(8, 0))  # healthy grid: the LP writes
    before = len(world.log.by("lp"))

    set_outage_state(world, "confirmed")
    for minute in (15, 30, 45):
        assert await lp_cycle(world, at(8, minute)) == ()
        outage_manager_cycle(world)

    assert len(world.log.by("lp")) == before  # no LP write during the outage
    assert world.coord.ems_shadow.suspended is True
    assert world.coord._lp_ran_this_refresh is False
    outage_writes = world.log.by("outage")
    assert len(outage_writes) == 3
    assert {target for _w, target, _d in outage_writes} == {BATTERY}


@requires_solver
async def test_recovery_first_cycle_uses_a_fresh_plan() -> None:
    world = build_world(auto=True)
    set_outage_state(world, "normal")
    await lp_cycle(world, at(8, 0))
    pre_outage_plan = world.plan_ids[-1]
    solves_before = len(world.coord.ems_shadow.solves)

    set_outage_state(world, "confirmed")
    await lp_cycle(world, at(8, 15))
    set_outage_state(world, "recovering")
    assert await lp_cycle(world, at(8, 30)) == ()  # still held back
    assert len(world.coord.ems_shadow.solves) == solves_before

    recovered_at = at(8, 50)
    set_outage_state(world, "normal")
    targets = await lp_cycle(world, at(8, 51))

    assert len(targets) == 1
    first_plan = world.plan_ids[-1]
    assert first_plan != pre_outage_plan
    solved_at = world.coord.ems_shadow.solves[-1]
    assert solved_at > recovered_at
    # A fresh loop solves with the initial trigger; the old plan was discarded.
    assert world.coord.ems_shadow.last_trigger == "initial"
    assert world.coord.ems_live.discards == 1


@requires_solver
async def test_shadow_mode_outage_manager_writes_nothing() -> None:
    world = build_world(auto=False)
    set_outage_state(world, "normal")
    await lp_cycle(world, at(8, 0))

    set_outage_state(world, "confirmed")
    for minute in (15, 30, 45):
        # Shadow: the LP is not suspended and keeps its own steering.
        assert lp_suspended_now(world.coord) is False
        await lp_cycle(world, at(8, minute))
        outage_manager_cycle(world)

    assert world.log.by("outage") == []
    assert world.executor.applied == []
    assert world.executor.restored == []


def test_gate_denies_every_action_outside_confirmed_automatic_control() -> None:
    world = build_world(auto=True)
    for state in ("normal", "suspected", "recovering"):
        set_outage_state(world, state)
        outage_manager_cycle(world)
    assert world.executor.applied == []
    with pytest.raises(PermissionError):
        ApprovedAction(BATTERY, "discharge", 1.0, "forged")
