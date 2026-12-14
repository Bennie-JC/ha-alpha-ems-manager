"""Suggest option values from the discovery profile.

Pure: no Home Assistant access and no writes. A suggestion is only a form
prefill; the user still has to submit it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .const import (
    CONF_BATTERY_CAPACITY_KWH,
    CONF_BATTERY_MAX_CHARGE_KW,
    CONF_BATTERY_MAX_DISCHARGE_KW,
)
from .ems.discovery.confidence import is_auto_accepted
from .ems.discovery.profile import InstallationProfile

_BATTERY_FIELDS = (
    (CONF_BATTERY_CAPACITY_KWH, "capacity_kwh_net"),
    (CONF_BATTERY_MAX_CHARGE_KW, "max_charge_kw"),
    (CONF_BATTERY_MAX_DISCHARGE_KW, "max_discharge_kw"),
)


def _total(batteries: tuple[Any, ...], attr: str) -> float | None:
    """Sum ``attr`` over all batteries; None unless every one has an accepted value."""
    total = 0.0
    for battery in batteries:
        item = getattr(battery, attr)
        if item is None or not is_auto_accepted(item):
            return None
        total += float(item.value)
    return total if total > 0 else None


def suggest_battery_options(
    profile: InstallationProfile | None,
    options: Mapping[str, Any],
    data: Mapping[str, Any],
) -> dict[str, Any]:
    """Return suggested battery option values for keys that were never stored.

    A key present in ``options`` or ``data`` -- including an explicit ``None``
    the user left by clearing the field -- is never suggested.
    """
    if profile is None or not profile.batteries:
        return {}
    batteries = tuple(profile.batteries)
    suggestions: dict[str, Any] = {}
    for key, attr in _BATTERY_FIELDS:
        if key in options or key in data:
            continue
        value = _total(batteries, attr)
        if value is not None:
            suggestions[key] = value
    return suggestions
