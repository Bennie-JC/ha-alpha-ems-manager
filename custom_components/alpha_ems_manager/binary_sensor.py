"""Binary sensor platform for Alpha EMS Manager: one ``problem`` entity.

On when any problem condition holds; the ``issues`` attribute lists short codes
among ``repair_open``, ``fallback_active`` and ``stale_data``. Off with an empty
list when healthy.

No new limits: staleness comes from the reasons the LP runner already writes
(``stale_prices`` / ``stale_pv_forecast``, bounded by the existing price and PV
forecast ages) and from the control coherence the coordinator already keeps.

Repairs are per domain, not per config entry (the issue ids carry no entry id),
so with two entries both show the same repair state.

The name is a literal English string, like the sensors, so the entity id stays
``binary_sensor.alpha_ems_problem`` in every language.
"""

from __future__ import annotations

from typing import Any, Final

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import AlphaEmsConfigEntry
from .const import (
    CONF_STEERING,
    DEFAULT_STEERING,
    DOMAIN,
    NAME,
    STEERING_EMS_LP,
)
from .coordinator import AlphaEmsCoordinator
from .ems.outage.grid_outage_view import GridOutageView, grid_outage_view

BINARY_SENSOR_PROBLEM: Final = "problem"
BINARY_SENSOR_GRID_OUTAGE: Final = "grid_outage"

ISSUE_REPAIR_OPEN: Final = "repair_open"
ISSUE_FALLBACK_ACTIVE: Final = "fallback_active"
ISSUE_STALE_DATA: Final = "stale_data"

#: Repairs issue ids that count as a problem, by prefix (an allow-list: any other
#: id, in particular the informational ``deprecated_sensor_*`` notices, is
#: ignored). A new problem family must be added here deliberately.
PROBLEM_ISSUE_PREFIXES: Final = (
    "ems_fallback_",
    "battery_owner_",
    "weather_degraded",
)

#: ``ems_live.reason`` values written by ``stale_input_reason``.
_STALE_REASONS: Final = frozenset({"stale_prices", "stale_pv_forecast"})


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AlphaEmsConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Alpha EMS problem binary sensor."""
    coordinator: AlphaEmsCoordinator = entry.runtime_data
    entities: list[BinarySensorEntity] = [AlphaEmsProblemBinarySensor(coordinator)]
    entities.append(AlphaEmsGridOutageBinarySensor(coordinator))
    async_add_entities(entities)


class AlphaEmsProblemBinarySensor(
    CoordinatorEntity[AlphaEmsCoordinator], BinarySensorEntity
):
    """On while a repair, a fallback or stale input is in force."""

    _attr_has_entity_name = True
    _attr_name = "Problem"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: AlphaEmsCoordinator) -> None:
        """Bind the sensor to its coordinator."""
        super().__init__(coordinator)
        entry = coordinator.entry
        self._attr_unique_id = f"{entry.entry_id}_{BINARY_SENSOR_PROBLEM}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Alpha EMS",
            model=NAME,
            entry_type=DeviceEntryType.SERVICE,
        )

    def _issues(self) -> list[str]:
        """Return the active problem codes, in a fixed order."""
        issues: list[str] = []
        registry = ir.async_get(self.hass)
        if any(
            issue_domain == DOMAIN and issue_id.startswith(PROBLEM_ISSUE_PREFIXES)
            for issue_domain, issue_id in registry.issues
        ):
            issues.append(ISSUE_REPAIR_OPEN)
        live = self.coordinator.ems_live
        # Own mode is the normal state outside ``ems_lp`` (the native fallback),
        # so it is only a problem when the LP was asked for and fell back.
        steering = self.coordinator.entry.options.get(CONF_STEERING, DEFAULT_STEERING)
        if steering == STEERING_EMS_LP and live.own_mode_active:
            issues.append(ISSUE_FALLBACK_ACTIVE)
        coherence = self.coordinator.coherence_state
        if live.reason in _STALE_REASONS or (
            coherence is not None and not coherence.usable
        ):
            issues.append(ISSUE_STALE_DATA)
        return issues

    @property
    def is_on(self) -> bool:
        """Return whether any problem condition holds."""
        return bool(self._issues())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the list of active problem codes."""
        return {"issues": self._issues()}


class AlphaEmsGridOutageBinarySensor(
    CoordinatorEntity[AlphaEmsCoordinator], BinarySensorEntity
):
    """On while the outage state is confirmed or partial (diagnostic).

    Always present. Unknown (no source found, or none readable) is a state, not
    unavailability; the ``reason`` attribute says why.
    """

    _attr_has_entity_name = True
    _attr_name = "Grid outage"
    _attr_translation_key = BINARY_SENSOR_GRID_OUTAGE
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: AlphaEmsCoordinator) -> None:
        """Bind the sensor to its coordinator."""
        super().__init__(coordinator)
        entry = coordinator.entry
        self._attr_unique_id = f"{entry.entry_id}_{BINARY_SENSOR_GRID_OUTAGE}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Alpha EMS",
            model=NAME,
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def suggested_object_id(self) -> str | None:
        """Keep ``binary_sensor.alpha_ems_grid_outage`` in every language."""
        return self._attr_name

    def _view(self) -> GridOutageView:
        data = self.coordinator.data
        outage = data.get("outage") if isinstance(data, dict) else None
        return grid_outage_view(outage)

    @property
    def is_on(self) -> bool | None:
        """Return whether the grid is confirmed or partly lost; None = unknown."""
        return self._view().is_on

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the source, the detection state, since and, if unknown, why."""
        view = self._view()
        attrs: dict[str, Any] = {
            "source": view.source,
            "detection_state": view.detection_state,
            "since": None if view.since is None else view.since.isoformat(),
        }
        if view.reason is not None:
            attrs["reason"] = view.reason
        return attrs
