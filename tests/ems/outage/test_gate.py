"""Tests for the outage actuation gate, including a mutation test."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.outage.actuators import ApprovedAction
from custom_components.alpha_ems_manager.ems.outage.gate import (
    ActuationGate,
    CandidateAction,
    Decision,
    GateState,
)
from custom_components.alpha_ems_manager.ems.outage.protected import DeviceRef

DEVICE = "switch.boiler"


def _action(device=DEVICE, categories=()):
    return CandidateAction(
        target_id=device,
        action="turn_off",
        value=None,
        reason="outage: shed",
        device_ref=DeviceRef(frozenset(categories)),
    )


def _state(**kw):
    base = {
        "auto_control": True,
        "outage_confirmed": True,
        "selected_devices": frozenset({DEVICE}),
        "user_held_devices": frozenset(),
    }
    base.update(kw)
    return GateState(**base)


REFUSALS = {
    "protected": (_action(categories=("ups_outlet",)), _state()),
    "not_selected": (_action(), _state(selected_devices=frozenset())),
    "user_held": (_action(), _state(user_held_devices=frozenset({DEVICE}))),
    "auto_off": (_action(), _state(auto_control=False)),
    "no_outage": (_action(), _state(outage_confirmed=False)),
}


def check_refusal(reason: str) -> None:
    """Assert the real gate refuses the case with its fixed reason."""
    action, state = REFUSALS[reason]
    decision = ActuationGate().authorize(action, state)
    assert decision.allowed is False
    assert decision.reason == reason
    assert decision.approved is None


@pytest.mark.parametrize("reason", sorted(REFUSALS))
def test_refusals(reason):
    check_refusal(reason)


def test_allowed_action_is_approved():
    decision = ActuationGate().authorize(_action(), _state())
    assert decision.allowed is True
    assert isinstance(decision.approved, ApprovedAction)
    assert decision.approved.target_id == DEVICE
    assert decision.approved.action == "turn_off"
    assert decision.approved.reason == "outage: shed"


def test_other_held_device_does_not_block():
    state = _state(user_held_devices=frozenset({"switch.test_other"}))
    assert ActuationGate().authorize(_action(), state).allowed is True


def test_extra_protected_category_refuses():
    gate = ActuationGate(extra_protected_categories=("custom_cat",))
    decision = gate.authorize(_action(categories=("custom_cat",)), _state())
    assert (decision.allowed, decision.reason) == (False, "protected")


def test_protected_wins_even_when_everything_else_allows():
    decision = ActuationGate().authorize(_action(categories=("uplink",)), _state())
    assert decision.reason == "protected"


def test_state_is_frozen_and_normalises_sets():
    state = GateState(True, True, {DEVICE}, [])  # type: ignore[arg-type]
    assert isinstance(state.selected_devices, frozenset)
    with pytest.raises(AttributeError):
        state.auto_control = False  # type: ignore[misc]


@pytest.mark.parametrize("reason", sorted(REFUSALS))
def test_mutation_allow_all_gate_fails_refusal_tests(monkeypatch, reason):
    def allow_all(self, action, state):
        return Decision(
            True,
            "approved",
            ApprovedAction(
                action.target_id,
                action.action,
                action.value,
                action.reason,
                token=_token(),
            ),
        )

    monkeypatch.setattr(ActuationGate, "authorize", allow_all)
    with pytest.raises(AssertionError):
        check_refusal(reason)


def _token():
    from custom_components.alpha_ems_manager.ems.outage import actuators

    return actuators._GATE_TOKEN
