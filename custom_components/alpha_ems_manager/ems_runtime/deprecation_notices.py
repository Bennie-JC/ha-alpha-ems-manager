"""One informational repair issue per deprecated sensor.

Notification only: it creates and deletes Home Assistant repair issues and writes
nothing to the device. The issue registry is not a write site of
``tests/test_ems_write_sites.py``; the entity registry removal of retired
sensors is (see ``remove_retired_sensor_entries``). The ``deprecated_sensor_`` id
prefix is deliberately not counted by ``binary_sensor.alpha_ems_problem``.

The sensor and its row in ``DEPRECATED_SENSORS`` are removed together in a later
release, so there is one removal path. A retired sensor (``RETIRED_SENSORS``) is
already gone; its row stays only to point at the replacement.
"""

from __future__ import annotations

from typing import Any

from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from ..const import (
    DOMAIN,
    SENSOR_BATTERY_THROUGHPUT,
    SENSOR_FORECAST_ERROR_WINDOW,
    SENSOR_FORECAST_ERROR_YESTERDAY,
    SENSOR_FORECAST_RELIABILITY,
    SENSOR_LEARNING_CONFIDENCE,
    SENSOR_LEARNING_DAYS,
    SENSOR_NG_THROUGHPUT_TODAY,
)

#: The load forecast-error trend sensor is generated per quantity in ``sensor.py``.
_TREND_LOAD = "forecast_error_trend_load"

#: (deprecated sensor key, replacement entity key). The replacement is named in
#: the issue text and in the sensor's ``deprecated_use`` attribute.
DEPRECATED_SENSORS: tuple[tuple[str, str], ...] = (
    (SENSOR_LEARNING_DAYS, _TREND_LOAD),
    (SENSOR_FORECAST_ERROR_YESTERDAY, SENSOR_FORECAST_RELIABILITY),
    (SENSOR_NG_THROUGHPUT_TODAY, SENSOR_BATTERY_THROUGHPUT),
    (SENSOR_LEARNING_CONFIDENCE, _TREND_LOAD),
    (SENSOR_FORECAST_ERROR_WINDOW, SENSOR_FORECAST_RELIABILITY),
)

#: Sensors that are gone: no entity is created any more. Their notice is raised
#: only when the entity registry still holds the entity (an upgrade), because an
#: automation can still point at it; a fresh install never had it. Their
#: ``unique_id`` is never reused. ``remove_retired_sensor_entries`` drops the
#: registry entry at setup; the recorder history is left alone.
RETIRED_SENSORS = frozenset(
    {
        SENSOR_LEARNING_CONFIDENCE,
        SENSOR_FORECAST_ERROR_WINDOW,
        SENSOR_NG_THROUGHPUT_TODAY,
    }
)

ISSUE_ID_PREFIX = "deprecated_sensor_"


def deprecated_use(sensor_key: str) -> str | None:
    """Return the replacement named for ``sensor_key``, or None."""
    for key, replacement in DEPRECATED_SENSORS:
        if key == sensor_key:
            return replacement
    return None


def _in_registry(hass: Any, entry_id: str, key: str) -> bool:
    """Whether this entry's entity registry still holds the sensor ``key``."""
    registry = er.async_get(hass)
    return (
        registry.async_get_entity_id("sensor", DOMAIN, f"{entry_id}_{key}") is not None
    )


def remove_retired_sensor_entries(hass: Any, entry_id: str) -> None:
    """Remove the registry entries of the retired sensors of this config entry.

    Only the exact unique id ``<entry_id>_<key>`` on the sensor platform is
    matched, for the keys in ``RETIRED_SENSORS``. Idempotent. The recorder is not
    called, so the history stays. Run it before ``sync_deprecation_issues`` so no
    notice is raised for a sensor that is gone.
    """
    registry = er.async_get(hass)
    for key in sorted(RETIRED_SENSORS):
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"{entry_id}_{key}")
        if entity_id is not None:
            registry.async_remove(entity_id)


def sync_deprecation_issues(hass: Any, entry_id: str) -> None:
    """Create one issue per deprecated sensor (idempotent by issue id).

    A retired sensor gets its issue only while the registry still holds it; an
    issue left over for one that is no longer registered is deleted.
    """
    for key, replacement in DEPRECATED_SENSORS:
        if key in RETIRED_SENSORS and not _in_registry(hass, entry_id, key):
            ir.async_delete_issue(hass, DOMAIN, f"{ISSUE_ID_PREFIX}{key}")
            continue
        ir.async_create_issue(
            hass,
            DOMAIN,
            f"{ISSUE_ID_PREFIX}{key}",
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=(
                "retired_sensor" if key in RETIRED_SENSORS else "deprecated_sensor"
            ),
            translation_placeholders={"sensor": key, "replacement": replacement},
        )


def clear_deprecation_issues(hass: Any, entry_id: str) -> None:
    """Delete every deprecation issue (entry unload)."""
    for key, _ in DEPRECATED_SENSORS:
        ir.async_delete_issue(hass, DOMAIN, f"{ISSUE_ID_PREFIX}{key}")
    ir.async_delete_issue(hass, DOMAIN, TARIFF_RULES_ISSUE_ID)


#: Repair issue raised while the statutory tariff rules are unconfirmed.
TARIFF_RULES_ISSUE_ID = "tariff_rules_missing"


def sync_tariff_rules_issue(hass: Any, missing: bool) -> None:
    """Raise the missing-tariff-rules issue, or delete it once the rules hold.

    Idempotent by issue id. Not fixable by a flow: the text points to the
    economics option ``tariff_rules_from``.
    """
    if not missing:
        ir.async_delete_issue(hass, DOMAIN, TARIFF_RULES_ISSUE_ID)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        TARIFF_RULES_ISSUE_ID,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=TARIFF_RULES_ISSUE_ID,
    )
