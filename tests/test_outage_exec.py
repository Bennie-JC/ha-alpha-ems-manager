"""Outage executor: gated, blocked and failing paths with fake actuators."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from custom_components.alpha_ems_manager.ems.outage.actuators import (
    ActionResult,
    ApprovedAction,
)
from custom_components.alpha_ems_manager.ems.outage.failsafe import FailsafeState
from custom_components.alpha_ems_manager.ems.outage.gate import (
    ActuationGate,
    CandidateAction,
    GateState,
)
from custom_components.alpha_ems_manager.ems.outage.plan import Plan, PlannedAction
from custom_components.alpha_ems_manager.ems.outage.register import (
    KIND_GENERIC,
    OutageRegister,
    RegisterEntry,
)
from custom_components.alpha_ems_manager.ems_runtime.outage_exec import (
    async_execute_plan,
)

MODULE = (
    Path(__file__).parent.parent
    / "custom_components"
    / "alpha_ems_manager"
    / "ems_runtime"
    / "outage_exec.py"
)
IDS = ("switch.a", "switch.b", "switch.c")


class _Store:
    register_corrupt = False

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    async def async_load_register(self) -> list[dict[str, Any]]:
        return list(self.rows)

    async def async_save_register(self, rows: list[dict[str, Any]]) -> None:
        self.rows = list(rows)


class _Actuator:
    def __init__(self, fail_on: str | None = None, raises: bool = False) -> None:
        self.applied: list[ApprovedAction] = []
        self.fail_on = fail_on
        self.raises = raises

    def apply(self, action: ApprovedAction) -> ActionResult:
        self.applied.append(action)
        if action.target_id == self.fail_on:
            if self.raises:
                raise RuntimeError("boom")
            return ActionResult(ok=False, dry_run=False, error="timeout")
        return ActionResult(ok=True, dry_run=False)

    def restore(self, action: ApprovedAction) -> ActionResult:  # pragma: no cover
        return ActionResult(ok=True, dry_run=False)


class _SpyFailsafe:
    shadow_forced = False

    def __init__(self) -> None:
        self.reasons: list[str] = []

    def trip(self, reason: str) -> tuple[FailsafeState, str]:
        self.reasons.append(reason)
        return FailsafeState(shadow_forced=True, reason=reason), reason


def _plan(ids=IDS) -> Plan:
    return Plan("survival", tuple(PlannedAction(i, "off", "r") for i in ids))


def _candidate(p: PlannedAction) -> CandidateAction:
    return CandidateAction(p.target_id, "turn_off", None, p.reason)


def _entry(c: CandidateAction) -> RegisterEntry:
    return RegisterEntry(c.target_id, KIND_GENERIC, "on", 1.0)


def _state(auto=True, confirmed=True, held=()) -> GateState:
    return GateState(auto, confirmed, frozenset(IDS), frozenset(held))


async def _run(actuator, state, failsafe=None, ids=IDS, hook=None):
    register = OutageRegister(_Store())
    report = await async_execute_plan(
        _plan(ids),
        gate=ActuationGate(),
        gate_state=state,
        actuator=actuator,
        register=register,
        failsafe=failsafe if failsafe is not None else FailsafeState(),
        build_candidate=_candidate,
        build_entry=_entry,
        on_trip=hook,
    )
    return report, register


async def test_applies_through_gate_and_records_every_change() -> None:
    actuator = _Actuator()
    report, register = await _run(actuator, _state())
    assert report.ran and report.applied == list(IDS) and report.failure is None
    assert [a.target_id for a in actuator.applied] == list(IDS)
    assert all(isinstance(a, ApprovedAction) for a in actuator.applied)
    assert [e.device_id for e in register.entries()] == list(IDS)


async def test_nothing_runs_with_auto_control_off() -> None:
    actuator = _Actuator()
    report, register = await _run(actuator, _state(auto=False))
    assert not report.ran and actuator.applied == [] and len(register) == 0


async def test_nothing_runs_without_confirmed_outage() -> None:
    actuator = _Actuator()
    report, register = await _run(actuator, _state(confirmed=False))
    assert not report.ran and actuator.applied == [] and len(register) == 0


async def test_gate_blocked_action_is_not_executed_or_recorded() -> None:
    actuator = _Actuator()
    report, register = await _run(actuator, _state(held=("switch.b",)))
    assert report.blocked == {"switch.b": "user_held"}
    assert report.applied == ["switch.a", "switch.c"]
    assert "switch.b" not in register and len(register) == 2


async def test_unselected_target_is_blocked_by_the_gate() -> None:
    actuator = _Actuator()
    report, _ = await _run(actuator, _state(), ids=("switch.test_zzz",))
    assert report.blocked == {"switch.test_zzz": "not_selected"}
    assert actuator.applied == []


async def test_failure_trips_failsafe_once_and_stops() -> None:
    actuator = _Actuator(fail_on="switch.b")
    spy = _SpyFailsafe()
    tripped: list[tuple[FailsafeState, str]] = []

    async def hook(state: FailsafeState, reason: str) -> None:
        tripped.append((state, reason))

    report, register = await _run(actuator, _state(), failsafe=spy, hook=hook)
    assert spy.reasons == ["timeout"]
    assert report.failure == "timeout"
    assert [a.target_id for a in actuator.applied] == ["switch.a", "switch.b"]
    assert report.applied == ["switch.a"]
    assert len(tripped) == 1 and tripped[0][0].shadow_forced is True
    # The failed device was not changed, so it is not in the register.
    assert [e.device_id for e in register.entries()] == ["switch.a"]


async def test_actuator_exception_counts_as_failure() -> None:
    actuator = _Actuator(fail_on="switch.a", raises=True)
    spy = _SpyFailsafe()
    report, _ = await _run(actuator, _state(), failsafe=spy)
    assert len(spy.reasons) == 1 and "RuntimeError" in spy.reasons[0]
    assert [a.target_id for a in actuator.applied] == ["switch.a"]
    assert report.failsafe.shadow_forced is True


async def test_latched_failsafe_executes_nothing() -> None:
    actuator = _Actuator()
    latched = FailsafeState(shadow_forced=True, reason="exception")
    report, _ = await _run(actuator, _state(), failsafe=latched)
    assert not report.ran and actuator.applied == []


def test_module_never_builds_an_approved_action() -> None:
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    names |= {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    called = {
        getattr(n.func, "id", getattr(n.func, "attr", None))
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
    }
    assert "ApprovedAction" not in called
    assert "_GATE_TOKEN" not in names
