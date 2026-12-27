"""Resolve wear, minimum trade gain and grid-charge margin with provenance (pure).

Precedence: a stored option (``override``) beats the shipped default
(``default_unconfirmed``). Wear has no default: ``resolve_wear_dc`` derives it
(``derived``), or uses the 0.06 ``fallback``. The three bases are disjoint, so
nothing is counted twice:

* ``minimum_trade_gain``: EUR per planning run
* ``grid_charge_margin``: EUR per grid-charged kWh
* ``wear``: EUR per kWh of DC discharge (charged once per cycle)
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from ...const import (
    CONF_GRID_CHARGE_MARGIN_EUR_PER_KWH,
    CONF_MINIMUM_TRADE_GAIN_EUR,
    DEFAULT_GRID_CHARGE_MARGIN_EUR_PER_KWH,
    DEFAULT_MINIMUM_TRADE_GAIN_EUR,
)
from ..provenance import SOURCE_DEFAULT_UNCONFIRMED, SOURCE_OVERRIDE, Sourced
from .wear_derivation import WearResolution, resolve_wear_dc
from .wear_model import SOURCE_INSUFFICIENT_EVIDENCE, wear_model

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


#: Wear is resolved by ``resolve_wear_dc`` and has no entry here.
WEAR_UNIT = "EUR/kWh throughput"
WEAR_INVESTMENT_BASIS = "full_installation_upper_bound"

#: name -> (option key, default, unit)
PARAMETERS: dict[str, tuple[str, float, str]] = {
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
    """The two defaulted parameters keyed by name (wear: ``resolve_wear_dc``)."""
    return {name: resolve_parameter(options, name) for name in PARAMETERS}


def provenance_report(
    options: Mapping[str, Any] | None,
    capacity_raise: float | None = None,
    capacity_evidence: str | None = None,
    wear: WearResolution | None = None,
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
    # ``wear`` is the resolution before any capacity raise; without one the
    # capacity is unknown (derived wear then falls back).
    base = wear or resolve_wear_dc(options, None, "option", 1.0, 1.0)
    model = wear_model(
        options,
        None,
        capacity_raise,
        capacity_evidence,
        base=base.eur_per_kwh_throughput,
        base_source=base.source,
    )
    report[PARAM_WEAR] = {
        "value": base.eur_per_kwh_throughput,
        "unit": WEAR_UNIT,
        "source": base.source,
        # The default investment is the battery installation only (no hybrid
        # boiler), as in const.py. The label value is kept for compatibility.
        "investment_basis": WEAR_INVESTMENT_BASIS,
        "confidence": None,
        # The capacity-trend evidence behind the raise, kept apart from the source.
        "capacity_evidence": (
            capacity_evidence
            if model["source"] == SOURCE_INSUFFICIENT_EVIDENCE
            else None
        ),
        "inputs": base.inputs,
        "bounds": model["bounds"],
        "stress_factor": model["stress_factor"],
    }
    return report
