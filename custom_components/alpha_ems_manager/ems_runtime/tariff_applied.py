"""Sync read access to the last auto-applied supplier period (for the sensor).

The record itself lives in the registry cache store (key ``last_applied``);
``ems_runtime.tariff_auto_confirm.async_auto_confirm`` fills this in-memory mirror at
setup and after every save, so a sensor never touches the disk.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from ..const import DOMAIN

MIRROR_KEY = "last_applied"


def _mirror(hass: HomeAssistant) -> dict[str, dict[str, Any]]:
    return hass.data.setdefault(DOMAIN, {}).setdefault(MIRROR_KEY, {})


def set_last_applied(
    hass: HomeAssistant, entry_id: str, record: dict[str, Any] | None
) -> None:
    """Fill (or, with ``None``, clear) the mirror of one entry."""
    if record is None:
        _mirror(hass).pop(entry_id, None)
    else:
        _mirror(hass)[entry_id] = dict(record)


def last_applied(hass: HomeAssistant, entry_id: str) -> dict[str, Any] | None:
    """The last auto-applied period of the entry, or ``None`` before any."""
    record = _mirror(hass).get(entry_id)
    return dict(record) if record else None


CANDIDATE_KEY = "registry_candidate"


def set_candidate_version(
    hass: HomeAssistant, entry_id: str, version: int | None
) -> None:
    """Mirror the cached registry candidate version (``None`` clears it)."""
    mirror = hass.data.setdefault(DOMAIN, {}).setdefault(CANDIDATE_KEY, {})
    if version is None:
        mirror.pop(entry_id, None)
    else:
        mirror[entry_id] = version


def candidate_version(hass: HomeAssistant | None, entry_id: str) -> int | None:
    """Version of the downloaded, not yet confirmed registry update, if any."""
    if hass is None:
        return None
    return hass.data.get(DOMAIN, {}).get(CANDIDATE_KEY, {}).get(entry_id)
