"""Outage PoE / network-port switching: builds unapproved candidate actions.

Pure code: no Home Assistant imports. A port is a generic HA ``switch``
entity. This module only builds a ``CandidateAction``; it never builds an
``ApprovedAction`` (only ``gate.py`` does) and never calls a service (that is
``outage_write.py``). Protected ports (uplink, gateway, HA host, inverter,
UPS network) and ports the owner did not choose are refused here with a
reason, and the gate re-checks both.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .gate import REASON_NOT_SELECTED, REASON_PROTECTED, CandidateAction
from .protected import DeviceRef, is_protected

ACTION_PORT_ON = "turn_on"
ACTION_PORT_OFF = "turn_off"
REASON_PORT_SHED = "outage: port off"
REASON_PORT_RESTORE = "outage: port on"


@dataclass(frozen=True)
class PortCandidate:
    """Result of building a port action: a candidate or a refusal reason."""

    candidate: CandidateAction | None
    refusal: str | None = None


def build_port_action(
    port_id: str,
    *,
    enable: bool,
    device_ref: DeviceRef,
    selected_ports: Iterable[str],
    extra_protected_categories: Iterable[str] = (),
) -> PortCandidate:
    """Return an unapproved candidate to switch a port, or a refusal reason."""
    if is_protected(device_ref, extra_protected_categories):
        return PortCandidate(None, REASON_PROTECTED)
    if port_id not in frozenset(selected_ports):
        return PortCandidate(None, REASON_NOT_SELECTED)
    return PortCandidate(
        CandidateAction(
            target_id=port_id,
            action=ACTION_PORT_ON if enable else ACTION_PORT_OFF,
            value=None,
            reason=REASON_PORT_RESTORE if enable else REASON_PORT_SHED,
            device_ref=device_ref,
        )
    )
