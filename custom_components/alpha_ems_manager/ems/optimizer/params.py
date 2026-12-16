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
from .wear_model import (
    SOURCE_INSUFFICIENT_EVIDENCE,
    combined_factor,
    wear_model,
)

PARAM_WEAR = "wear"
PARAM_MIN_TRADE_GAIN = "minimum_trade_gain"
PARAM_GRID_CHARGE_MARGIN = "grid_charge_margin"
PARAM_SEASON = "season"

#: Season factor on the grid-charge margin, applied before the single LP solve.
#: Both factors are 1.0 (no public source for any other value yet), so plans do
#: not change; the source is ``default_unconfirmed``. The factor never touches a
#: floor.
SEASON_MARGIN_FACTOR: dict[str, float] = {"winter": 1.0, "summer": 1.0}
SEASON_FACTOR_UNIT = "factor on grid_charge_margin"


def season_margin_factor(season: str | None) -> float:
    """The margin factor for ``season``; 1.0 for an unknown or missing season."""
    value = SEASON_MARGIN_FACTOR.get(season) if isinstance(season, str) else None
    if isinstance(value, int | float) and math.isfinite(value) and value >= 0:
        return float(value)
    return 1.0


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


def resolve_wear_value(
    options: Mapping[str, Any] | None,
    base_value: float,
    capacity_raise: float | None = None,
) -> float:
    """The one wear value (EUR per AC kWh) for planning and the missed value.

    ``base_value`` is the configured value resolved at entry load. An override
    option wins unchanged; otherwise the capacity-trend raise scales the base
    through the bounded combined factor (1.0..2.0), never a second multiplier.
    """
    key = PARAMETERS[PARAM_WEAR][0]
    if _usable((options or {}).get(key)):
        return base_value
    factor = combined_factor(None, capacity_raise)
    return base_value if factor is None else base_value * factor


def provenance_report(
    options: Mapping[str, Any] | None,
    capacity_raise: float | None = None,
    capacity_evidence: str | None = None,
) -> dict[str, dict[str, Any]]:
    """Diagnostics block: value, unit, source and confidence per parameter."""
    report: dict[str, dict[str, Any]] = {
        name: {
            "value": item.value,
            "unit": PARAMETERS[name][2],
            "source": item.source,
            "confidence": item.confidence,
        }
        for name, item in resolve_parameters(options).items()
    }
    report[PARAM_SEASON] = {
        "value": {k: season_margin_factor(k) for k in SEASON_MARGIN_FACTOR},
        "unit": SEASON_FACTOR_UNIT,
        "source": SOURCE_DEFAULT_UNCONFIRMED,
        "confidence": None,
    }
    wear = wear_model(options, None, capacity_raise, capacity_evidence)
    report[PARAM_WEAR].update(
        bounds=wear["bounds"], stress_factor=wear["stress_factor"]
    )
    if wear["source"] == SOURCE_INSUFFICIENT_EVIDENCE:
        report[PARAM_WEAR]["source"] = SOURCE_INSUFFICIENT_EVIDENCE
    return report
