"""Display functions of the energy-dashboard devices and their repair issues.

Two vocabularies stay apart: the *display function* (the eight values of the
appliance classifier, shown to the user) and the *stored role*
(``DEVICE_ROLES``, the only thing written to ``CONF_DEVICE_ROLES``). A function
only suggests a role (``FUNCTION_TO_ROLE``); a role is stored only when the
user picks it, through the energy step or the repair fix flow, and every such
choice is recorded in ``CONF_DEVICE_ROLES_CONFIRMED``.

Results live in memory on the coordinator and are recomputed at each setup.
Each ``UNCERTAIN`` device the user has not confirmed gets one fixable repair
issue. The issue registry is not a write site of the safety checklist.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from ..const import CONF_DEVICE_ROLES, CONF_DEVICE_ROLES_CONFIRMED, DOMAIN
from ..ems.discovery.classify.appliance import (
    AIR_CONDITIONER,
    BOILER,
    DISHWASHER,
    DRYER,
    EV_CHARGER,
    HEAT_PUMP,
    WASHING_MACHINE,
    classify_appliance,
)
from ..ems.discovery.confidence import Confidence
from ..ems.discovery.display import resolve_display
from ..ems.discovery.snapshot import RegistrySnapshot

_LOGGER = logging.getLogger(__name__)

ISSUE_PREFIX = "device_function_"

#: Suggested stored role per display function; unknown values map to ``base``.
FUNCTION_TO_ROLE: dict[str, str] = {
    BOILER: "boiler",
    EV_CHARGER: "ev",
    AIR_CONDITIONER: "airco",
    HEAT_PUMP: "airco",
    WASHING_MACHINE: "deferrable",
    DRYER: "deferrable",
    DISHWASHER: "deferrable",
    "other": "base",
}


@dataclass(frozen=True)
class DeviceFunction:
    """What one energy-dashboard device is (display only)."""

    name: str
    area: str | None
    function: str
    suggested_role: str
    confidence: Confidence
    entity_ids: tuple[str, ...]


def suggested_role(function: str) -> str:
    """Return the stored role a display function suggests."""
    return FUNCTION_TO_ROLE.get(function, "base")


def _stored_roles(options: Mapping[str, Any]) -> dict[str, Any]:
    stored = options.get(CONF_DEVICE_ROLES)
    return dict(stored) if isinstance(stored, dict) else {}


def confirmed_device_ids(options: Mapping[str, Any]) -> frozenset[str]:
    """Statistic ids whose role the user set or confirmed.

    Without the marker key every stored role other than ``base`` counts as
    confirmed (and a stored ``base`` does not); with it, the marker decides.
    """
    marker = options.get(CONF_DEVICE_ROLES_CONFIRMED)
    if marker is not None:
        return frozenset(
            item for item in (marker if isinstance(marker, list) else []) if item
        )
    return frozenset(
        stat_id for stat_id, role in _stored_roles(options).items() if role != "base"
    )


def with_confirmed(options: Mapping[str, Any], added: Iterable[str]) -> list[str]:
    """Return the marker list with ``added`` ids, seeded when the key is absent."""
    return sorted(confirmed_device_ids(options) | set(added))


def compute_device_functions(
    snapshot: RegistrySnapshot, options: Mapping[str, Any]
) -> dict[str, DeviceFunction]:
    """Classify the device behind every stored statistic id (pure).

    A statistic id with no snapshot entity (an external statistic), or whose
    entity has no device, is skipped.
    """
    entities = {e.entity_id: e for e in snapshot.entities}
    by_device: dict[str, list[str]] = {}
    for entity in snapshot.entities:
        if entity.device_id:
            by_device.setdefault(entity.device_id, []).append(entity.entity_id)
    results: dict[str, DeviceFunction] = {}
    for stat_id in _stored_roles(options):
        entity = entities.get(stat_id)
        if entity is None or not entity.device_id:
            continue
        entity_ids = tuple(sorted(by_device[entity.device_id]))
        found = classify_appliance(snapshot, entity_ids)
        info = resolve_display(snapshot, stat_id)
        results[stat_id] = DeviceFunction(
            name=info.name,
            area=info.area_name,
            function=found.value,
            suggested_role=suggested_role(found.value),
            confidence=found.confidence,
            entity_ids=entity_ids,
        )
    return results


def device_function_results(coordinator: Any) -> tuple[DeviceFunction, ...]:
    """Stored results sorted by area then name; ``()`` while none were computed."""
    results = getattr(coordinator, "device_functions", None)
    if not results:
        return ()
    return tuple(
        sorted(results.values(), key=lambda r: ((r.area or "").lower(), r.name.lower()))
    )


def issue_id(entry_id: str, stat_id: str) -> str:
    """Stable repair issue id of one statistic id."""
    return f"{ISSUE_PREFIX}{entry_id}_{stat_id}"


def is_device_function_issue(issue: str) -> bool:
    return issue.startswith(ISSUE_PREFIX)


def clear_device_function_issues(hass: HomeAssistant, entry_id: str) -> None:
    """Remove every device-function issue of ``entry_id``."""
    prefix = f"{ISSUE_PREFIX}{entry_id}_"
    registry = ir.async_get(hass)
    for domain, existing in list(registry.issues):
        if domain == DOMAIN and existing.startswith(prefix):
            ir.async_delete_issue(hass, DOMAIN, existing)


def sync_device_function_issues(
    hass: HomeAssistant,
    entry_id: str,
    results: Mapping[str, DeviceFunction],
    options: Mapping[str, Any],
) -> None:
    """One issue per uncertain, unconfirmed device; none for anything else."""
    confirmed = confirmed_device_ids(options)
    wanted = {
        stat_id: result
        for stat_id, result in results.items()
        if result.confidence is Confidence.UNCERTAIN and stat_id not in confirmed
    }
    prefix = f"{ISSUE_PREFIX}{entry_id}_"
    wanted_ids = {issue_id(entry_id, stat_id) for stat_id in wanted}
    for domain, existing in list(ir.async_get(hass).issues):
        if (
            domain == DOMAIN
            and existing.startswith(prefix)
            and existing not in wanted_ids
        ):
            ir.async_delete_issue(hass, DOMAIN, existing)
    for stat_id, result in wanted.items():
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id(entry_id, stat_id),
            is_fixable=True,
            data={
                "entry_id": entry_id,
                "stat_id": stat_id,
                "name": result.name,
                "area": result.area or "-",
                "function": result.function.replace("_", " "),
                "suggested_role": result.suggested_role,
            },
            severity=ir.IssueSeverity.WARNING,
            translation_key="device_function_unconfirmed",
            translation_placeholders={
                "name": result.name,
                "area": result.area or "-",
            },
        )


async def async_apply_device_functions(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Classify the dashboard devices, hold the results, sync the issues.

    Never raises: a failure leaves the results empty and the issues removed.
    """
    coordinator = entry.runtime_data
    try:
        from ..ems.discovery.reader import async_read_snapshot

        snapshot = await async_read_snapshot(hass)
        results = compute_device_functions(snapshot, entry.options)
        coordinator.device_functions = results
        sync_device_function_issues(hass, entry.entry_id, results, entry.options)
    except Exception:  # discovery must never break setup
        _LOGGER.warning("Device function classification failed; no results")
        coordinator.device_functions = None
        clear_device_function_issues(hass, entry.entry_id)
