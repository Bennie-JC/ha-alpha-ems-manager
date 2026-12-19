"""How the EMS's own floor hold is classified by the ownership rule (#2069, #2113).

**Does the floor hold write the marker? Yes, since #2113.** ``plan_dispatch_floor_hold``
returns stage one, ``plan_marker_claim``, followed by ``plan_dispatch_arm`` (mode,
power, cutoff, duration, PV, enable last), exactly like every own arm. The hold
writes no execution record: its claim is the hold record (``_floor_hold`` and its
persisted copy), recorded before the first write, and the hold ends the moment a
run record exists.

**Result.** While the coordinator holds ``_floor_hold`` and the read-back matches
it exactly, the state is ``own_hold`` with the marker on (every current hold) or
off (a hold written before the marker was claimed), and a planned start is not
inhibited. Without that exact match the hold is not ours to prove: with the
marker on it is ``unproven``, without it ``foreign``, and ``decide`` refuses the
start either way. Ownership is never inferred from matching parameters alone. A
restart loses the memory until it is restored from the persisted record (#2116).
The tests below pin that, and pin that recorded causation (a record naming the
run, with the readback reflecting it) is what yields ``degraded`` instead.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.alphaess_adapter import DeviceSnapshot
from custom_components.alpha_ems_manager.const import (
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_STATE_UNPROVEN,
    OWNERSHIP_OWN_HOLD,
    OWNERSHIP_OWNED,
)
from custom_components.alpha_ems_manager.coordinator import (
    _DISPATCH_WRITE_REFUSED_STATES,
    DISPATCH_WRITE_NONE,
    AlphaEmsCoordinator,
    _dispatch_write_authority,
)
from custom_components.alpha_ems_manager.execution import (
    EXECUTION_STATE_INHIBITED,
    OWNERSHIP_DEGRADED,
    OWNERSHIP_FOREIGN,
    OWNERSHIP_UNPROVEN,
    decide,
    measure_progress,
    ownership_of,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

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


def _coordinator(record=None, hold=None, carried=None) -> AlphaEmsCoordinator:
    """Return a coordinator carrying only what ``_evidence_for`` reads."""
    coordinator = object.__new__(AlphaEmsCoordinator)
    coordinator.store = SimpleNamespace(
        execution_record=record, floor_hold=None, schedule_save=lambda: None
    )
    coordinator._plan = None
    coordinator._quarter = None
    coordinator._carried = carried
    coordinator._floor_hold = hold
    coordinator._release_receipt = None
    return coordinator


def _own_hold_coordinator(**kw) -> AlphaEmsCoordinator:
    """A coordinator holding a 20 % floor, with a charge run being admitted."""
    carried = SimpleNamespace(intent=EXECUTION_INTENT_GRID_CHARGE, run_id="run-1")
    return _coordinator(hold=(20, NOW), carried=carried, **kw)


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


def _hold_evidence(coordinator, **over):
    return coordinator._evidence_for(_snapshot(**over), NOW)


@pytest.mark.parametrize(
    "over",
    [
        {"dispatch_selected_mode": 1},
        {"dispatch_setpoint_kw": -2.0},
        {"dispatch_cutoff_percent": 20.6},
        {"dispatch_duration_minutes": 7.0},
    ],
)
def test_a_marked_readback_mismatch_is_unproven_never_own_hold(over) -> None:
    evidence = _hold_evidence(_own_hold_coordinator(), owner_marker=True, **over)
    assert ownership_of(evidence) == OWNERSHIP_UNPROVEN
    # Never touched and never started over: the decision stops at ``unproven``.
    assert _decide(evidence).state == EXECUTION_STATE_UNPROVEN


def test_the_marker_without_the_in_memory_hold_is_unproven() -> None:
    carried = SimpleNamespace(intent=EXECUTION_INTENT_GRID_CHARGE, run_id="run-1")
    coordinator = _coordinator(hold=None, carried=carried)
    evidence = _hold_evidence(coordinator, owner_marker=True)
    assert ownership_of(evidence) == OWNERSHIP_UNPROVEN


def test_a_run_record_beside_the_marked_hold_is_never_own_hold() -> None:
    record = {"run_id": "other-run", "intent": EXECUTION_INTENT_GRID_CHARGE}
    evidence = _hold_evidence(_own_hold_coordinator(record=record), owner_marker=True)
    assert evidence.own_floor_hold is False
    assert ownership_of(evidence) != OWNERSHIP_OWN_HOLD


def test_own_hold_is_not_owned_and_gets_no_dispatch_write() -> None:
    assert OWNERSHIP_OWN_HOLD != OWNERSHIP_OWNED
    assert OWNERSHIP_OWN_HOLD != OWNERSHIP_DEGRADED
    assert OWNERSHIP_OWN_HOLD in _DISPATCH_WRITE_REFUSED_STATES
    assert _dispatch_write_authority(OWNERSHIP_OWN_HOLD) == DISPATCH_WRITE_NONE


def _lifecycle(*, arming: bool) -> str:
    coordinator = _own_hold_coordinator()
    coordinator._plan = None
    return coordinator._lifecycle_state_from(
        ownership_state=OWNERSHIP_OWN_HOLD,
        stop_reason=None,
        resetting=False,
        releasing=False,
        arming=arming,
        now=NOW,
    )


def test_own_hold_lifecycle_is_never_a_foreign_or_executing_state() -> None:
    assert _lifecycle(arming=True) == "starting"
    assert _lifecycle(arming=False) in {"idle", "admitted"}


@pytest.mark.parametrize(
    "over",
    [
        {"dispatch_selected_mode": 1},
        {"dispatch_setpoint_kw": -2.0},
        {"dispatch_setpoint_kw": 2.0},
        {"dispatch_cutoff_percent": 20.6},
        {"dispatch_cutoff_percent": 19.4},
        {"dispatch_duration_minutes": 7.0},
        {"dispatch_duration_minutes": None},
    ],
)
def test_a_readback_mismatch_stays_foreign(over) -> None:
    evidence = _hold_evidence(_own_hold_coordinator(), **over)
    assert ownership_of(evidence) == OWNERSHIP_FOREIGN


def test_without_the_in_memory_hold_it_stays_foreign() -> None:
    carried = SimpleNamespace(intent=EXECUTION_INTENT_GRID_CHARGE, run_id="run-1")
    evidence = _hold_evidence(_coordinator(hold=None, carried=carried))
    assert ownership_of(evidence) == OWNERSHIP_FOREIGN


def test_a_run_record_means_the_hold_is_not_claimed() -> None:
    record = {"run_id": "other-run", "intent": EXECUTION_INTENT_GRID_CHARGE}
    evidence = _hold_evidence(_own_hold_coordinator(record=record))
    assert evidence.own_floor_hold is False
    assert ownership_of(evidence) != OWNERSHIP_OWN_HOLD


def test_an_inactive_dispatch_is_not_a_hold() -> None:
    evidence = _hold_evidence(_own_hold_coordinator(), dispatch_active=False)
    assert evidence.own_floor_hold is False


# ---------------------------------------------------------------------------
# AC-6: the start that takes over from a hold never writes a cutoff below the
# read-back inverter cutoff (synthetic values), and own_hold is not "owned" for
# the safety and sensor consumers.
# ---------------------------------------------------------------------------


def test_safety_and_sensor_consumers_do_not_treat_own_hold_as_owned() -> None:
    from custom_components.alpha_ems_manager import safety, sensor

    decision = safety.authorize_reset(
        ownership=OWNERSHIP_OWN_HOLD,
        stopping_action="charge",
        stop_reason="user_switched_off",
        steps_planned=1,
        intent=EXECUTION_INTENT_GRID_CHARGE,
    )
    assert decision.authorized is False
    assert sensor.OWNERSHIP_OWNED != OWNERSHIP_OWN_HOLD


def _cutoff_steps(commands) -> list[float]:
    from custom_components.alpha_ems_manager.alphaess_device import (
        DISPATCH_CUTOFF_SOC,
    )

    return [c.value for c in commands if c.entity_id == DISPATCH_CUTOFF_SOC]


@pytest.mark.usefixtures("control_surface", "confirmed_tariffs")
async def test_a_start_whose_cutoff_would_undercut_the_inverter_is_not_armed(
    hass, setup_integration, frank
) -> None:
    from custom_components.alpha_ems_manager.const import CONTROL_MODE_ACTIVE

    from .test_stage_b_command_path import CAMPAIGN, sweep
    from .test_stage_b_runtime import prepared

    coordinator = await prepared(hass, setup_integration, frank, CONTROL_MODE_ACTIVE)
    # A read-back above the highest cutoff a start can compute (synthetic).
    coordinator._discharge_cutoff_readback = lambda: 101
    await sweep(coordinator, CAMPAIGN[:2])
    assert _cutoff_steps(coordinator._pending_commands) == []


# -- restart: the persisted hold record (#2116) -------------------------------


def _restart_pair(hass, hass_storage):
    """Two coordinators on separate LearningStores sharing one storage."""
    from custom_components.alpha_ems_manager.storage import LearningStore

    first = object.__new__(AlphaEmsCoordinator)
    first.store = LearningStore(hass, "entry-restart")
    first._floor_hold = None
    second = object.__new__(AlphaEmsCoordinator)
    second.store = LearningStore(hass, "entry-restart")
    second._floor_hold = None
    second._plan = None
    second._quarter = None
    second._carried = SimpleNamespace(
        intent=EXECUTION_INTENT_GRID_CHARGE, run_id="run-1"
    )
    second._release_receipt = None
    return first, second


async def _restart(hass, hass_storage, hold, now):
    first, second = _restart_pair(hass, hass_storage)
    first._set_floor_hold(hold)
    await first.store.async_save_now()
    await second.store.async_load("UTC")
    second._restore_floor_hold(now)
    return first, second


def _mode_hold_coordinator(written: int, **kw) -> AlphaEmsCoordinator:
    coordinator = _own_hold_coordinator(**kw)
    coordinator._floor_hold_written_mode = written
    return coordinator


_MODE1 = {"dispatch_selected_mode": 1, "dispatch_duration_minutes": 3.0}


def test_written_mode_2_with_a_mode_1_readback_is_not_own() -> None:
    evidence = _hold_evidence(_mode_hold_coordinator(2), **_MODE1)
    assert evidence.own_floor_hold is False


def test_written_mode_1_with_a_mode_2_readback_is_not_own() -> None:
    evidence = _hold_evidence(
        _mode_hold_coordinator(1),
        dispatch_selected_mode=2,
        dispatch_duration_minutes=3.0,
    )
    assert evidence.own_floor_hold is False


@pytest.mark.parametrize(
    "over",
    [
        {"dispatch_setpoint_kw": 2.0},
        {"dispatch_cutoff_percent": 20.6},
        {"dispatch_cutoff_percent": 19.4},
        {"dispatch_duration_minutes": 7.0},
    ],
)
def test_a_mode_1_hold_with_another_mismatch_is_not_own(over) -> None:
    evidence = _hold_evidence(_mode_hold_coordinator(1), **{**_MODE1, **over})
    assert evidence.own_floor_hold is False
