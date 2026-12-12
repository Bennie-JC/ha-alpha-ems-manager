"""Outage resolver: effective priority and allowed actions per device.

Pure function, no Home Assistant imports. A device setting beats its area
setting. A device that is not selected resolves to ``None``: selecting an
area never implies selecting its devices. An unselected area contributes no
setting, so a selected device in it is resolved from its own entry alone.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from .const import ACTION_OFF, PRIORITY_P0
from .policy_schema import KIND_AREA, KIND_DEVICE, OutagePolicy, TargetPolicy


@dataclass(frozen=True)
class ResolvedDevice:
    """Effective policy of one selected device."""

    priority: str
    allowed_actions: frozenset[str] = field(default_factory=frozenset)


def _lookup(policy: OutagePolicy, kind: str) -> dict[str, TargetPolicy]:
    return {t.target_id: t for t in policy.targets if t.kind == kind}


def _resolved(target: TargetPolicy) -> ResolvedDevice:
    actions = target.allowed_actions
    if target.priority == PRIORITY_P0:
        actions = actions - {ACTION_OFF}
    return ResolvedDevice(target.priority, frozenset(actions))


def resolve_devices(
    policy: OutagePolicy,
    device_areas: Mapping[str, str | None],
    selected_areas: Iterable[str] = (),
    selected_devices: Iterable[str] = (),
) -> dict[str, ResolvedDevice | None]:
    """Resolve every device in ``device_areas`` (device id -> area id or None).

    Returns a dict in sorted device-id order. The value is ``None`` for a
    device that is not selected, or selected without any applicable setting.
    """
    areas = _lookup(policy, KIND_AREA)
    devices = _lookup(policy, KIND_DEVICE)
    chosen_areas = frozenset(selected_areas)
    chosen_devices = frozenset(selected_devices)
    result: dict[str, ResolvedDevice | None] = {}
    for device_id in sorted(device_areas):
        result[device_id] = None
        if device_id not in chosen_devices:
            continue
        target = devices.get(device_id)
        if target is None:
            area_id = device_areas[device_id]
            if area_id is not None and area_id in chosen_areas:
                target = areas.get(area_id)
        if target is not None:
            result[device_id] = _resolved(target)
    return result


def resolve_device(
    policy: OutagePolicy,
    device_id: str,
    area_id: str | None,
    selected_areas: Iterable[str] = (),
    selected_devices: Iterable[str] = (),
) -> ResolvedDevice | None:
    """Resolve one device; ``None`` when it must not be acted on."""
    return resolve_devices(
        policy, {device_id: area_id}, selected_areas, selected_devices
    )[device_id]
