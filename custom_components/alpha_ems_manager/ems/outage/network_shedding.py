"""Late-phase shedding proposals for allow-listed non-essential network gear.

Pure code: no Home Assistant imports. ``plan_network_shedding`` only proposes
``CandidateAction`` objects (via ``network_actuator``); it never builds an
``ApprovedAction`` (only ``gate.py`` does) and never calls an actuator. The
gate decides and executes. Only devices on the owner's allow-list are ever
proposed, protected devices are refused, and nothing is proposed before the
late phase. Every proposal is marked ``restore_first`` so recovery puts the
shed equipment back before anything else.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from .budget import Budget
from .gate import CandidateAction
from .network_actuator import build_port_action
from .protected import DeviceRef

PHASE_EARLY = "early"
PHASE_LATE = "late"


@dataclass(frozen=True)
class SheddableDevice:
    """An allow-listed device: its id, category metadata and measured power."""

    device_id: str
    device_ref: DeviceRef = field(default_factory=DeviceRef)
    power_w: float | None = None


@dataclass(frozen=True)
class NetworkShedProposal:
    """One proposed shed (turn off) plus the matching restore candidate."""

    candidate: CandidateAction
    restore: CandidateAction
    power_w: float
    restore_first: bool = True


@dataclass(frozen=True)
class NetworkSheddingResult:
    """Proposals and the estimated gain; ``gain_w`` is 0.0 when empty."""

    proposals: tuple[NetworkShedProposal, ...] = ()
    gain_w: float = 0.0
    refused: tuple[str, ...] = ()


def _known_power(value: float | None) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    out = float(value)
    return out if math.isfinite(out) and out > 0.0 else None


def plan_network_shedding(
    budget: Budget,
    allowlist: Mapping[str, SheddableDevice] | Iterable[SheddableDevice],
    phase: str,
    extra_protected_categories: Iterable[str] = (),
) -> NetworkSheddingResult:
    """Propose shedding of allow-listed network devices in the late phase.

    The gain is the summed power of the proposed devices, capped at the
    sheddable load of ``budget`` when that is known. Devices with unknown power
    are still proposed (they are allow-listed) but add no gain.
    """
    if phase != PHASE_LATE:
        return NetworkSheddingResult()
    devices = allowlist.values() if isinstance(allowlist, Mapping) else allowlist
    devices = sorted(devices, key=lambda d: d.device_id)
    selected = frozenset(d.device_id for d in devices)
    extra = tuple(extra_protected_categories)
    proposals: list[NetworkShedProposal] = []
    refused: list[str] = []
    for dev in devices:
        off = build_port_action(
            dev.device_id,
            enable=False,
            device_ref=dev.device_ref,
            selected_ports=selected,
            extra_protected_categories=extra,
        )
        on = build_port_action(
            dev.device_id,
            enable=True,
            device_ref=dev.device_ref,
            selected_ports=selected,
            extra_protected_categories=extra,
        )
        if off.candidate is None or on.candidate is None:
            refused.append(dev.device_id)
            continue
        power = _known_power(dev.power_w) or 0.0
        proposals.append(NetworkShedProposal(off.candidate, on.candidate, power))
    gain = sum(p.power_w for p in proposals)
    cap = budget.sheddable_load_w
    if cap is not None:
        gain = min(gain, max(0.0, cap))
    return NetworkSheddingResult(tuple(proposals), gain, tuple(refused))


def restore_order(proposals: Iterable[NetworkShedProposal]) -> list[CandidateAction]:
    """Restore candidates of shed network devices, to be restored first."""
    return [p.restore for p in proposals if p.restore_first]
