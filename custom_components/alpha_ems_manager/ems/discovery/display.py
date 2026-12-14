"""Pure display-name resolver for devices and statistic ids.

No Home Assistant import. Name precedence: device ``name_by_user`` > device
name > energy-preferences name > entity friendly name (exact area prefix
stripped) > the id itself (``source="fallback"``).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from .snapshot import RegistrySnapshot

_GENERIC_NAME = re.compile(r"^device_\d+$", re.IGNORECASE)


@dataclass(frozen=True)
class DisplayInfo:
    name: str
    area_name: str | None
    source: str


def _clean(value: str | None) -> str:
    """Return the stripped value, or "" when empty or a generic device_<n>."""
    text = (value or "").strip()
    return "" if _GENERIC_NAME.match(text) else text


def _strip_area(friendly: str, area_name: str | None) -> str:
    if not area_name:
        return friendly
    prefix = f"{area_name} "
    if friendly.startswith(prefix):
        stripped = friendly[len(prefix) :].strip()
        if stripped:
            return stripped
    return friendly


def resolve_display(
    snapshot: RegistrySnapshot,
    stat_or_entity_id: str,
    prefs_name: str | None = None,
    friendly_names: Mapping[str, str] | None = None,
) -> DisplayInfo:
    """Resolve the name and area to show for an entity or statistic id."""
    entity = next(
        (e for e in snapshot.entities if e.entity_id == stat_or_entity_id), None
    )
    device = None
    if entity is not None and entity.device_id:
        device = next(
            (d for d in snapshot.devices if d.device_id == entity.device_id), None
        )

    area_names = {a.area_id: a.name for a in snapshot.areas}
    area_id = (entity.area_id if entity else None) or (
        device.area_id if device else None
    )
    area_name = (area_names.get(area_id) or None) if area_id else None

    prefs = _clean(prefs_name)
    if device is not None:
        for source, value in (
            ("device_user", device.name_by_user),
            ("device", device.name),
        ):
            name = _clean(value)
            if name:
                return DisplayInfo(name, area_name, source)
    if prefs:
        return DisplayInfo(prefs, area_name, "preferences")
    if entity is not None:
        friendly = _clean((friendly_names or {}).get(stat_or_entity_id))
        if friendly:
            return DisplayInfo(_strip_area(friendly, area_name), area_name, "friendly")
    return DisplayInfo(stat_or_entity_id, area_name, "fallback")
