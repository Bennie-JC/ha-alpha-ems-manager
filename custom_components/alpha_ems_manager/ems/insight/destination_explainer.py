"""Per-destination value comparison for one decision (pure Python).

Each destination of a kWh (battery, boiler, EV, export) gets one value in
EUR per kWh. Three kinds of "return" must not be mixed, so every value here is
a *plan-time* marginal value of one kWh (not a hindsight or a settled figure),
with a fixed definition:

* export  = the export price (EUR/kWh) received for feeding the kWh in.
* battery = avoided import price x round-trip efficiency, minus the wear cost
  per kWh (EUR/kWh) of cycling the battery.
* boiler  = avoided heat cost per kWh of heat (EUR/kWh) that the boiler's
  alternative heat source would have cost.
* ev      = the shortfall price (EUR/kWh) of energy missing at departure, or
  the avoided import price when no shortfall is priced.

A value whose inputs are missing is ``None`` ("unavailable"), never 0.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

BATTERY = "battery"
BOILER = "boiler"
EV = "ev"
EXPORT = "export"

#: Tie-break order when two values are equal (deterministic).
DESTINATIONS = (BATTERY, BOILER, EV, EXPORT)

DEFINITIONS: Mapping[str, str] = {
    EXPORT: "export price in EUR/kWh",
    BATTERY: (
        "avoided import price x round-trip efficiency minus wear cost, in EUR/kWh"
    ),
    BOILER: "avoided heat cost per kWh of heat, in EUR/kWh",
    EV: "shortfall price, or avoided import price, in EUR/kWh",
}

_NAME_NL = {
    BATTERY: "de batterij",
    BOILER: "de boiler",
    EV: "de EV",
    EXPORT: "export",
}
_NAME_EN = {
    BATTERY: "the battery",
    BOILER: "the boiler",
    EV: "the EV",
    EXPORT: "export",
}


@dataclass(frozen=True)
class AlternativeValue:
    """One destination with its value and the definition of that value."""

    destination: str
    #: EUR/kWh; ``None`` means unavailable (an input is missing).
    value_eur_per_kwh: float | None
    definition: str

    @property
    def available(self) -> bool:
        return self.value_eur_per_kwh is not None


@dataclass(frozen=True)
class DestinationExplanation:
    """The chosen destination, the reasons and all alternatives."""

    #: ``None`` when no destination has an available value.
    chosen: str | None
    runner_up: str | None
    reason_en: str
    reason_nl: str
    alternatives: tuple[AlternativeValue, ...]


def _battery(
    import_price: float | None, efficiency: float | None, wear: float | None
) -> float | None:
    if import_price is None or efficiency is None or wear is None:
        return None
    return import_price * efficiency - wear


def _ev(shortfall_price: float | None, import_price: float | None) -> float | None:
    if shortfall_price is not None:
        return shortfall_price
    return import_price


def explain_destination(
    *,
    export_price: float | None,
    import_price: float | None,
    round_trip_efficiency: float | None,
    battery_wear_eur_per_kwh: float | None,
    boiler_heat_cost_eur_per_kwh: float | None,
    ev_shortfall_price: float | None = None,
) -> DestinationExplanation:
    """Pick the destination with the highest value and explain it (EN + NL).

    ``ev_shortfall_price`` falls back to ``import_price`` (avoided import).
    """
    values = {
        EXPORT: export_price,
        BATTERY: _battery(
            import_price, round_trip_efficiency, battery_wear_eur_per_kwh
        ),
        BOILER: boiler_heat_cost_eur_per_kwh,
        EV: _ev(ev_shortfall_price, import_price),
    }
    alternatives = tuple(
        AlternativeValue(d, values[d], DEFINITIONS[d]) for d in DESTINATIONS
    )
    ranked = sorted(
        (d for d in DESTINATIONS if values[d] is not None),
        key=lambda d: -values[d],  # stable: ties keep DESTINATIONS order
    )
    if not ranked:
        return DestinationExplanation(
            None,
            None,
            "No destination can be valued: inputs are unavailable.",
            "Geen bestemming te waarderen: invoer niet beschikbaar.",
            alternatives,
        )
    chosen = ranked[0]
    runner = ranked[1] if len(ranked) > 1 else None
    if runner is None:
        en = (
            f"Chosen: {_NAME_EN[chosen]} at {values[chosen]:.3f} EUR/kWh; "
            "no other destination has an available value."
        )
        nl = (
            f"Gekozen: {_NAME_NL[chosen]} met {values[chosen]:.3f} EUR/kWh; "
            "geen andere bestemming heeft een beschikbare waarde."
        )
    else:
        en = (
            f"Chosen: {_NAME_EN[chosen]} at {values[chosen]:.3f} EUR/kWh; "
            f"runner-up: {_NAME_EN[runner]} at {values[runner]:.3f} EUR/kWh."
        )
        nl = (
            f"Gekozen: {_NAME_NL[chosen]} met {values[chosen]:.3f} EUR/kWh; "
            f"tweede keuze: {_NAME_NL[runner]} met {values[runner]:.3f} EUR/kWh."
        )
    return DestinationExplanation(chosen, runner, en, nl, alternatives)
