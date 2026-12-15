"""How the EMS's own restart floor hold is classified by the ownership rule (#2069).

**Does the floor hold write the marker? No.** ``plan_dispatch_floor_hold`` returns
``plan_dispatch_arm`` (stage two: mode, power, cutoff, duration, PV, enable last)
and ``plan_dispatch_arm`` has no ``BOOLEAN_EXECUTION_OWNER`` step; the marker is
stage one, ``plan_marker_claim``, which the hold never calls. Nor does the hold
write an execution record (``_floor_hold`` is in memory only, and the hold ends the
moment a record exists).

**Result.** After a restart the in-memory hold is gone. A hold the EMS wrote
before the restart is still on the inverter, with the marker off and no record.
Through ``_evidence_for`` and ``ownership_of`` that is ``foreign``, and ``decide``
refuses with ``foreign_dispatch``: an LP charge start is blocked while the hold
runs (until its dead-man expires). That is the intended safety rule, not a bug to
relax: with no recorded causation an EMS-written hold and somebody else's dispatch
are indistinguishable, and ownership is never inferred from matching parameters.
The tests below pin that, and pin that recorded causation (a record naming the
run, with the readback reflecting it) is what yields ``degraded`` instead.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from custom_components.alpha_ems_manager.alphaess_adapter import DeviceSnapshot
from custom_components.alpha_ems_manager.alphaess_device import (
    BOOLEAN_EXECUTION_OWNER,
    plan_dispatch_floor_hold,
)
from custom_components.alpha_ems_manager.const import EXECUTION_INTENT_GRID_CHARGE
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.execution import (
    EXECUTION_STATE_INHIBITED,
    OWNERSHIP_DEGRADED,
    OWNERSHIP_FOREIGN,
    decide,
    measure_progress,
    ownership_of,
)

NOW = datetime(2027, 1, 12, 10, 0, tzinfo=UTC)


def _snapshot(**over) -> DeviceSnapshot:
    base = {
        "dispatch_active": True,
        "dispatch_start": None,
        "dispatch_mode": None,
        "dispatch_power_w": None,
        "dispatch_soc_percent": None,
        "dispatch_time_s": None,
        "active_modes": (),
        "owner_marker": False,
        "dispatch_enabled": True,
        "dispatch_selected_mode": 2,  # SoC control, as the floor hold writes it
        "dispatch_setpoint_kw": 0.0,
        "dispatch_cutoff_percent": 20.0,
        "dispatch_duration_minutes": 20.0,
        "dispatch_pv_enabled": True,
    }
    base.update(over)
    return DeviceSnapshot(**base)


def _coordinator(record=None) -> AlphaEmsCoordinator:
    """Return a coordinator carrying only what ``_evidence_for`` reads."""
    coordinator = object.__new__(AlphaEmsCoordinator)
    coordinator.store = SimpleNamespace(execution_record=record)
    coordinator._plan = None
    coordinator._quarter = None
    coordinator._carried = None
    coordinator._release_receipt = None
    return coordinator


def _progress():
    return measure_progress(accumulated_kwh=None, soc_delta_kwh=None)


def _decide(evidence):
    return decide(
        mode_executes=True,
        mode_off=False,
        targets=(),
        now=NOW,
        evidence=evidence,
        progress=_progress(),
    )


def test_the_floor_hold_writes_no_marker() -> None:
    steps = plan_dispatch_floor_hold(20, 20)
    assert steps
    assert all(step.entity_id != BOOLEAN_EXECUTION_OWNER for step in steps)


def test_a_restart_floor_hold_with_no_record_is_foreign_and_blocks_a_start() -> None:
    coordinator = _coordinator(record=None)
    evidence = coordinator._evidence_for(_snapshot(), NOW)

    assert evidence.marker_on is False
    assert ownership_of(evidence) == OWNERSHIP_FOREIGN
    assert coordinator._ownership_now(_snapshot(), NOW) == OWNERSHIP_FOREIGN

    decision = _decide(evidence)
    assert decision.state == EXECUTION_STATE_INHIBITED
    assert decision.inhibit_reason == "foreign_dispatch"
    assert decision.stop_reason is None


def test_a_foreign_dispatch_stays_foreign_even_when_it_looks_like_a_hold() -> None:
    """Parameters alone never grant causation, and a foreign charge is foreign."""
    coordinator = _coordinator(record=None)
    for over in ({}, {"dispatch_setpoint_kw": -4.0}, {"dispatch_setpoint_kw": 3.0}):
        evidence = coordinator._evidence_for(_snapshot(**over), NOW)
        assert ownership_of(evidence) == OWNERSHIP_FOREIGN


def test_a_record_of_another_run_does_not_make_a_hold_ours() -> None:
    record = {"run_id": "other-run", "intent": EXECUTION_INTENT_GRID_CHARGE}
    coordinator = _coordinator(record=record)
    evidence = coordinator._evidence_for(_snapshot(), NOW, run_id="this-run")
    assert ownership_of(evidence) == OWNERSHIP_FOREIGN


def test_recorded_causation_is_what_yields_degraded() -> None:
    """With a record naming the run and a matching readback, no marker: degraded."""
    record = {
        "run_id": "run-1",
        "intent": EXECUTION_INTENT_GRID_CHARGE,
        "power_kw": 0.0,
        "cutoff_soc_percent": 20,
        "duration_minutes": 20,
        "written_at": NOW.isoformat(),
    }
    coordinator = _coordinator(record=record)
    evidence = coordinator._evidence_for(_snapshot(), NOW)
    assert ownership_of(evidence) == OWNERSHIP_DEGRADED
