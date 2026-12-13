"""Tests for the outage ownership bridge and its link to the gate."""

from __future__ import annotations

from custom_components.alpha_ems_manager.ems.outage.gate import (
    REASON_APPROVED,
    REASON_USER_HELD,
    ActuationGate,
    CandidateAction,
    GateState,
)
from custom_components.alpha_ems_manager.ems.outage.ownership_bridge import (
    HeldState,
    record_change,
    release,
    user_held_devices,
)

DEVICE = "switch.boiler"
OTHER = "switch.test_heater"


def _is_own(ctx):
    return ctx == "own-ctx"


def _authorize(held, device=DEVICE):
    state = GateState(
        auto_control=True,
        outage_confirmed=True,
        selected_devices=frozenset({DEVICE, OTHER}),
        user_held_devices=held,
    )
    action = CandidateAction(device, "turn_off", None, "outage: shed")
    return ActuationGate().authorize(action, state)


def test_user_change_holds_device_and_gate_refuses():
    state = record_change(HeldState(), DEVICE, "c1", "user-1", None, _is_own)
    held = user_held_devices(state)
    assert held == frozenset({DEVICE})
    decision = _authorize(held)
    assert not decision.allowed
    assert decision.reason == REASON_USER_HELD
    assert _authorize(held, OTHER).reason == REASON_APPROVED


def test_own_write_and_automation_do_not_hold():
    s = record_change(HeldState(), DEVICE, "own-ctx", "user-1", None, _is_own)
    s = record_change(s, DEVICE, "c2", None, "parent", _is_own)
    s = record_change(s, DEVICE, "c3", None, None, _is_own)
    assert user_held_devices(s) == frozenset()


def test_hold_survives_later_own_and_automation_changes():
    s = record_change(HeldState(), DEVICE, "c1", "user-1", None, _is_own)
    s = record_change(s, DEVICE, "own-ctx", None, None, _is_own)
    s = record_change(s, DEVICE, "c2", None, None, _is_own)
    assert user_held_devices(s) == frozenset({DEVICE})


def test_release_only_on_hand_back():
    s = record_change(HeldState(), DEVICE, "c1", "user-1", None, _is_own)
    s = record_change(s, OTHER, "c2", "user-1", None, _is_own)
    assert user_held_devices(s) == frozenset({DEVICE, OTHER})
    s = release(s, DEVICE)
    assert user_held_devices(s) == frozenset({OTHER})
    assert _authorize(user_held_devices(s)).reason == REASON_APPROVED
    assert release(s, "switch.test_unknown") == s


def test_controlled_filter():
    s = record_change(HeldState(), DEVICE, "c1", "user-1", None, _is_own)
    s = record_change(s, "light.test_other", "c2", "user-1", None, _is_own)
    assert user_held_devices(s, [DEVICE, OTHER]) == frozenset({DEVICE})
    assert user_held_devices(s, []) == frozenset()
