"""Find the inverter's phase-voltage entities without any manual setting.

Pure code on an immutable registry snapshot. The inverter devices come from
the discovery classifiers; the phase sources are the voltage sensors (device
class ``voltage``, unit ``V``) of those devices and of their child devices.
Selection never looks at entity names, so it works for any inverter
integration. Nothing is read from a device and nothing is written.
"""

from __future__ import annotations

from ..discovery.classify import run_classifiers
from ..discovery.snapshot import RegistrySnapshot

MAX_PHASES = 3


def _inverter_device_ids(snapshot: RegistrySnapshot) -> set[str]:
    """Return the recognised inverter devices plus all their child devices."""
    profile = run_classifiers(snapshot)
    found = {inv.ref for inv in profile.inverters}
    if not found:
        return set()
    grew = True
    while grew:
        grew = False
        for device in snapshot.devices:
            if device.via_device_id in found and device.device_id not in found:
                found.add(device.device_id)
                grew = True
    return found


def detect_phase_voltages(snapshot: RegistrySnapshot) -> dict[str, str]:
    """Return ``phase_1..phase_3`` -> entity id, or ``{}`` when none is found."""
    try:
        devices = _inverter_device_ids(snapshot)
    except Exception:
        return {}
    if not devices:
        return {}
    ids = sorted(
        e.entity_id
        for e in snapshot.entities
        if e.device_id in devices
        and e.device_class == "voltage"
        and e.unit == "V"
        and not e.disabled
        and not e.hidden
    )[:MAX_PHASES]
    return {f"phase_{i}": eid for i, eid in enumerate(ids, start=1)}
