"""The PV-switch flag: the mode-1 flag plus the PV read-back condition."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.alphaess_adapter import (
    DeviceSnapshot,
    GateResult,
    pv_switch_gate,
)

OPEN = GateResult(True, "open")
CLOSED = GateResult(False, "shadow_evidence_missing")


def _snap(pv: bool | None) -> DeviceSnapshot:
    return DeviceSnapshot(
        dispatch_active=False,
        dispatch_start=None,
        dispatch_mode=None,
        dispatch_power_w=None,
        dispatch_soc_percent=None,
        dispatch_time_s=None,
        active_modes=(),
        dispatch_pv_enabled=pv,
    )


@pytest.mark.parametrize("pv", [True, False, None])
@pytest.mark.parametrize("last", [True, False, None])
def test_closed_whenever_mode1_is_closed(pv, last) -> None:
    assert pv_switch_gate(CLOSED, _snap(pv), last) == GateResult(False, "mode1_closed")
    assert pv_switch_gate(CLOSED, None, last) == GateResult(False, "mode1_closed")


@pytest.mark.parametrize("last", [True, False, None])
@pytest.mark.parametrize("snap", [None, _snap(None)])
def test_unreadable_readback_closes(snap, last) -> None:
    assert pv_switch_gate(OPEN, snap, last) == GateResult(
        False, "pv_switch_readback_unavailable"
    )


@pytest.mark.parametrize("pv", [True, False])
def test_recorded_command_differing_from_readback_closes(pv) -> None:
    assert pv_switch_gate(OPEN, _snap(pv), not pv) == GateResult(
        False, "pv_switch_readback_mismatch"
    )


@pytest.mark.parametrize("pv", [True, False])
def test_matching_recorded_command_is_open(pv) -> None:
    assert pv_switch_gate(OPEN, _snap(pv), pv) == GateResult(True, "open")


@pytest.mark.parametrize("pv", [True, False])
def test_no_history_does_not_close_the_flag(pv) -> None:
    assert pv_switch_gate(OPEN, _snap(pv), None) == GateResult(True, "open")


@pytest.mark.parametrize("last", [True, False, None])
def test_active_mode_open_mode1_keeps_the_readback_conditions(last) -> None:
    """An active-mode mode-1 gate (no shadow evidence) opens the PV switch only
    through the same read-back conditions."""
    from custom_components.alpha_ems_manager.alphaess_adapter import mode1_gate
    from tests.test_dispatch_surface import _gate_snapshot, _recognised

    mode1 = mode1_gate(
        _recognised(True), _gate_snapshot(), False, require_shadow_evidence=False
    )
    assert mode1 == OPEN
    assert pv_switch_gate(mode1, None, last).open is False
    assert pv_switch_gate(mode1, _snap(None), last).open is False
    assert pv_switch_gate(mode1, _snap(True), False) == GateResult(
        False, "pv_switch_readback_mismatch"
    )
