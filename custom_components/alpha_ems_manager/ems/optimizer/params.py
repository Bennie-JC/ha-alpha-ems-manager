"""Resolve wear, minimum trade gain and grid-charge margin with provenance (pure).

Precedence: a stored option (``override``) beats the shipped default
(``default_unconfirmed``). No ``derived`` value is produced here. The three
bases are disjoint, so nothing is counted twice:

* ``minimum_trade_gain``: EUR per planning run
* ``grid_charge_margin``: EUR per grid-charged kWh
* ``wear``: EUR per kWh of AC throughput
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from ...const import (
    CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
    CONF_GRID_CHARGE_MARGIN_EUR_PER_KWH,
    CONF_MINIMUM_TRADE_GAIN_EUR,
    DEFAULT_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
    DEFAULT_GRID_CHARGE_MARGIN_EUR_PER_KWH,
    DEFAULT_MINIMUM_TRADE_GAIN_EUR,
)
from ..provenance import SOURCE_DEFAULT_UNCONFIRMED, SOURCE_OVERRIDE, Sourced

PARAM_WEAR = "wear"
PARAM_MIN_TRADE_GAIN = "minimum_trade_gain"
PARAM_GRID_CHARGE_MARGIN = "grid_charge_margin"

#: name -> (option key, default, unit)
PARAMETERS: dict[str, tuple[str, float, str]] = {
    PARAM_WEAR: (
        CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
        DEFAULT_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
        "EUR/kWh throughput",
    ),
    PARAM_MIN_TRADE_GAIN: (
        CONF_MINIMUM_TRADE_GAIN_EUR,
        DEFAULT_MINIMUM_TRADE_GAIN_EUR,
        "EUR/run",
    ),
    PARAM_GRID_CHARGE_MARGIN: (
        CONF_GRID_CHARGE_MARGIN_EUR_PER_KWH,
        DEFAULT_GRID_CHARGE_MARGIN_EUR_PER_KWH,
        "EUR/kWh grid",
    ),
}


def _usable(value: Any) -> bool:
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    )


def resolve_parameter(options: Mapping[str, Any] | None, name: str) -> Sourced:
    """One parameter: a usable stored value is an override, else the default."""
    key, default, _unit = PARAMETERS[name]
    stored = (options or {}).get(key)
    if _usable(stored):
        return Sourced(float(stored), SOURCE_OVERRIDE)
    return Sourced(float(default), SOURCE_DEFAULT_UNCONFIRMED)


def resolve_parameters(options: Mapping[str, Any] | None) -> dict[str, Sourced]:
    """All three parameters keyed by name."""
    return {name: resolve_parameter(options, name) for name in PARAMETERS}


def provenance_report(options: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Diagnostics block: value, unit, source and confidence per parameter."""
    return {
        name: {
            "value": item.value,
            "unit": PARAMETERS[name][2],
            "source": item.source,
            "confidence": item.confidence,
        }
        for name, item in resolve_parameters(options).items()
    }
