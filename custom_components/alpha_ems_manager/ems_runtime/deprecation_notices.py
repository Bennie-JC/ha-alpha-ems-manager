"""One informational repair issue per deprecated sensor.

Notification only: it creates and deletes Home Assistant repair issues and writes
nothing to the device. The issue registry is not a write site of
``tests/test_ems_write_sites.py``. The ``deprecated_sensor_`` id prefix is
deliberately not counted by ``binary_sensor.alpha_ems_problem``.

The sensor and its row in ``DEPRECATED_SENSORS`` are removed together in a later
release, so there is one removal path.
"""

from __future__ import annotations

from typing import Any

from homeassistant.helpers import issue_registry as ir

from ..const import (
    DOMAIN,
    SENSOR_BATTERY_THROUGHPUT,
    SENSOR_FORECAST_ERROR_WINDOW,
    SENSOR_FORECAST_ERROR_YESTERDAY,
    SENSOR_LEARNING_CONFIDENCE,
    SENSOR_LEARNING_DAYS,
    SENSOR_NG_THROUGHPUT_TODAY,
)

#: (deprecated sensor key, replacement entity key). The replacement is named in
#: the issue text and in the sensor's ``deprecated_use`` attribute.
DEPRECATED_SENSORS: tuple[tuple[str, str], ...] = (
    (SENSOR_LEARNING_DAYS, SENSOR_LEARNING_CONFIDENCE),
    (SENSOR_FORECAST_ERROR_YESTERDAY, SENSOR_FORECAST_ERROR_WINDOW),
    (SENSOR_NG_THROUGHPUT_TODAY, SENSOR_BATTERY_THROUGHPUT),
)

ISSUE_ID_PREFIX = "deprecated_sensor_"

#: Sensors whose notice also says they must not be used as an energy source.
_ENERGY_NOTICE_KEYS = frozenset({SENSOR_NG_THROUGHPUT_TODAY})


def deprecated_use(sensor_key: str) -> str | None:
    """Return the replacement named for ``sensor_key``, or None."""
    for key, replacement in DEPRECATED_SENSORS:
        if key == sensor_key:
            return replacement
    return None


def sync_deprecation_issues(hass: Any, entry_id: str) -> None:
    """Create one issue per deprecated sensor (idempotent by issue id)."""
    for key, replacement in DEPRECATED_SENSORS:
        ir.async_create_issue(
            hass,
            DOMAIN,
            f"{ISSUE_ID_PREFIX}{key}",
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=(
                "deprecated_sensor_energy"
                if key in _ENERGY_NOTICE_KEYS
                else "deprecated_sensor"
            ),
            translation_placeholders={"sensor": key, "replacement": replacement},
        )


def clear_deprecation_issues(hass: Any, entry_id: str) -> None:
    """Delete every deprecation issue (entry unload)."""
    for key, _ in DEPRECATED_SENSORS:
        ir.async_delete_issue(hass, DOMAIN, f"{ISSUE_ID_PREFIX}{key}")
