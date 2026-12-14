"""Group device-less entities into pseudo-devices (weak grouping evidence).

Entities without a registry device are clustered by config entry and the
first token of their object id. Both must match, so unrelated sensors of
different integrations are never merged. Real devices are never touched.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .snapshot import EntitySnap

PSEUDO_PREFIX = "pseudo:"
# Grouping is circumstantial evidence: consumers must weigh it low.
WEAK_WEIGHT = 0.25
MIN_GROUP_SIZE = 2


@dataclass(frozen=True)
class PseudoDevice:
    pseudo_id: str
    config_entry_id: str
    prefix: str
    entity_ids: tuple[str, ...]
    weak: bool = True
    weight: float = WEAK_WEIGHT


def is_pseudo_id(device_id: str | None) -> bool:
    return bool(device_id) and str(device_id).startswith(PSEUDO_PREFIX)


def _prefix(entity_id: str) -> str:
    object_id = entity_id.split(".", 1)[-1]
    return object_id.split("_", 1)[0]


def group_deviceless(entities: Iterable[EntitySnap]) -> dict[str, PseudoDevice]:
    """Map pseudo-device id to its group for entities without a device."""
    buckets: dict[tuple[str, str], list[str]] = {}
    for e in entities:
        if e.device_id or not e.config_entry_id:
            continue
        prefix = _prefix(e.entity_id)
        if not prefix:
            continue
        buckets.setdefault((e.config_entry_id, prefix), []).append(e.entity_id)
    out: dict[str, PseudoDevice] = {}
    for (entry, prefix), ids in sorted(buckets.items()):
        if len(ids) < MIN_GROUP_SIZE:
            continue
        pid = f"{PSEUDO_PREFIX}{entry}:{prefix}"
        out[pid] = PseudoDevice(pid, entry, prefix, tuple(sorted(ids)))
    return out


def add_pseudo_devices(
    by_device: dict[str, list[EntitySnap]], entities: Iterable[EntitySnap]
) -> dict[str, PseudoDevice]:
    """Add pseudo-devices to ``by_device`` in place and return the groups."""
    entities = list(entities)
    groups = group_deviceless(entities)
    by_id = {e.entity_id: e for e in entities}
    for pid, group in groups.items():
        by_device[pid] = [by_id[i] for i in group.entity_ids]
    return groups
