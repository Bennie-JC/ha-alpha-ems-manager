"""A view of yesterday's forecast error, read from the coordinator data.

The ``forecast_error_yesterday`` sensor is retired (#1502), but the day-level
scoring behind it still lives in ``coordinator.data["forecast_yesterday_error"]``.
The scoring tests read it through this view, shaped like the state the sensor
used to publish.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import DOMAIN

COMPARISON_BASIS = (
    "baseline house load (measured minus any configured flexible load), "
    "compared only on intervals where both a prediction and a trustworthy "
    "measurement exist"
)

_FACT_KEYS = (
    "absolute_error_kwh",
    "error_percent",
    "predicted_kwh",
    "actual_kwh",
    "mae_kwh_per_interval",
    "intervals_compared",
    "intervals_in_day",
    "horizon_days",
)


def yesterday_view(hass: HomeAssistant) -> SimpleNamespace:
    """Return ``state`` and ``attributes`` as the retired sensor published them."""
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    coordinator = entry.runtime_data
    if not coordinator.last_update_success:
        return SimpleNamespace(state="unavailable", attributes={})
    facts = (coordinator.data or {}).get("forecast_yesterday_error")
    if not facts:
        return SimpleNamespace(
            state="unknown",
            attributes={
                "comparison_basis": COMPARISON_BASIS,
                "intervals_compared": None,
            },
        )
    value = facts.get("signed_error_kwh")
    attributes: dict[str, Any] = {key: facts.get(key) for key in _FACT_KEYS}
    attributes["comparison_basis"] = COMPARISON_BASIS
    return SimpleNamespace(
        state="unknown" if value is None else str(value), attributes=attributes
    )
