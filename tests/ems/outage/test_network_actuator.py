"""Tests for the outage network-port candidate builder."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.outage.actuators import ApprovedAction
from custom_components.alpha_ems_manager.ems.outage.gate import (
    REASON_NOT_SELECTED,
    REASON_PROTECTED,
    ActuationGate,
    CandidateAction,
    GateState,
)
from custom_components.alpha_ems_manager.ems.outage.network_actuator import (
    build_port_action,
)
from custom_components.alpha_ems_manager.ems.outage.protected import DeviceRef

PORT = "switch.test_poe_port_1"


def _state(**kw):
    base = {
        "auto_control": True,
        "outage_confirmed": True,
        "selected_devices": frozenset({PORT}),
    }
    base.update(kw)
    return GateState(**base)


@pytest.mark.parametrize(
    "category",
    ["uplink", "gateway_restart", "ha_host", "inverter_port", "network_plug"],
)
def test_protected_port_refused_with_reason(category):
    result = build_port_action(
        PORT,
        enable=False,
        device_ref=DeviceRef(frozenset({category})),
        selected_ports={PORT},
    )
    assert result.candidate is None
    assert result.refusal == REASON_PROTECTED


def test_extra_protected_category_refused():
    result = build_port_action(
        PORT,
        enable=False,
        device_ref=DeviceRef(frozenset({"custom"})),
        selected_ports={PORT},
        extra_protected_categories=("custom",),
    )
    assert result.refusal == REASON_PROTECTED


def test_unselected_port_refused():
    result = build_port_action(
        PORT, enable=False, device_ref=DeviceRef(), selected_ports=set()
    )
    assert result.candidate is None
    assert result.refusal == REASON_NOT_SELECTED


def test_allowed_port_gives_unapproved_candidate():
    result = build_port_action(
        PORT, enable=False, device_ref=DeviceRef(), selected_ports={PORT}
    )
    assert result.refusal is None
    assert isinstance(result.candidate, CandidateAction)
    assert not isinstance(result.candidate, ApprovedAction)
    assert result.candidate.action == "turn_off"
    assert (
        build_port_action(
            PORT, enable=True, device_ref=DeviceRef(), selected_ports={PORT}
        ).candidate.action
        == "turn_on"
    )


def test_gate_approves_allowed_candidate():
    candidate = build_port_action(
        PORT, enable=False, device_ref=DeviceRef(), selected_ports={PORT}
    ).candidate
    decision = ActuationGate().authorize(candidate, _state())
    assert decision.allowed
    assert isinstance(decision.approved, ApprovedAction)
    assert decision.approved.target_id == PORT


def test_gate_refuses_protected_and_unselected_candidates():
    gate = ActuationGate()
    protected = CandidateAction(
        PORT, "turn_off", None, "x", DeviceRef(frozenset({"uplink"}))
    )
    assert gate.authorize(protected, _state()).reason == REASON_PROTECTED
    unselected = build_port_action(
        PORT, enable=False, device_ref=DeviceRef(), selected_ports={PORT}
    ).candidate
    decision = gate.authorize(unselected, _state(selected_devices=frozenset()))
    assert decision.reason == REASON_NOT_SELECTED
