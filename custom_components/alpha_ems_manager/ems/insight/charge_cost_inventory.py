"""Average-cost inventory of the battery content (sunk-cost bookkeeping).

Charging adds kWh DC at a cost; discharging removes kWh at the running
average, so a discharge never changes the average purchase price. Shadow and
display use only: nothing here steers the inverter, the reserve or the plan.

Cost rule (a convention, stated here once):

* Grid-charged energy is valued at the quarter import price.
* PV-charged energy is valued at its opportunity value as the EMS defines it:
  the export price floored at zero, i.e. what the same kWh would have earned
  exported (the same floor ``accounting.stored_value_eur_kwh`` applies).
* ``grid_share`` (0..1) blends the two for one quarter. The full grid/PV split
  with migration is out of scope here.
* A quarter with an unknown price or flow yields an unknown state (reason
  code, figures ``None``), never 0. The unknown state is sticky: later
  quarters cannot repair a stock whose cost basis is lost.

Within one quarter the charge is booked before the discharge (the order inside
a quarter is not known), so a quarter that charges and discharges does not
report a spurious shortfall.

Efficiency and wear are inputs in the ``accounting.py`` convention
(round-trip percent, one-way efficiency is its square root); not recomputed.
Pure: no I/O and no Home Assistant imports.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

REASON_UNKNOWN_PRICE = "unknown_price"
REASON_UNKNOWN_FLOW = "unknown_flow"
REASON_UNKNOWN_GRID_SHARE = "unknown_grid_share"
REASON_UNKNOWN_EFFICIENCY = "unknown_efficiency"
REASON_UNKNOWN_WEAR = "unknown_wear"
REASON_EMPTY = "empty_stock"

_EPS = 1e-9


@dataclass(frozen=True)
class InventoryState:
    """Battery content: kWh DC and the original purchase value of it."""

    kwh_dc: float = 0.0
    value_eur: float = 0.0
    unknown_reason: str | None = None
    shortfall_kwh: float = 0.0

    @property
    def is_unknown(self) -> bool:
        return self.unknown_reason is not None


@dataclass(frozen=True)
class CostPerKwh:
    """A figure or ``None`` with the reason it is unknown."""

    value: float | None
    reason: str | None = None


def _finite(x: object) -> bool:
    return (
        isinstance(x, (int, float))
        and not isinstance(x, bool)
        and math.isfinite(float(x))
    )


def _unknown(state: InventoryState, reason: str) -> InventoryState:
    return InventoryState(0.0, 0.0, state.unknown_reason or reason, 0.0)


def total_value_eur(state: InventoryState) -> float | None:
    """Original purchase value of the remaining content (kWh x average)."""
    if state.is_unknown:
        return None
    return state.value_eur


def average_price_eur_kwh(state: InventoryState) -> CostPerKwh:
    """Weighted average purchase price of the remaining content."""
    if state.is_unknown:
        return CostPerKwh(None, state.unknown_reason)
    if state.kwh_dc <= _EPS:
        return CostPerKwh(None, REASON_EMPTY)
    return CostPerKwh(state.value_eur / state.kwh_dc)


def apply_quarter(
    state: InventoryState,
    charge_dc_kwh: float | None,
    discharge_dc_kwh: float | None,
    import_price: float | None,
    export_price: float | None,
    grid_share: float | None = 1.0,
) -> InventoryState:
    """Return the new state after one quarter; the input is never mutated."""
    if state.is_unknown:
        return state
    if not _finite(charge_dc_kwh) or not _finite(discharge_dc_kwh):
        return _unknown(state, REASON_UNKNOWN_FLOW)
    charge = float(charge_dc_kwh)
    discharge = float(discharge_dc_kwh)
    if charge < 0 or discharge < 0:
        return _unknown(state, REASON_UNKNOWN_FLOW)

    kwh = state.kwh_dc
    value = state.value_eur
    if charge > 0:
        if not _finite(grid_share) or not 0.0 <= float(grid_share) <= 1.0:
            return _unknown(state, REASON_UNKNOWN_GRID_SHARE)
        share = float(grid_share)
        # Only the price a share actually uses has to be known.
        if share > 0 and not _finite(import_price):
            return _unknown(state, REASON_UNKNOWN_PRICE)
        if share < 1 and not _finite(export_price):
            return _unknown(state, REASON_UNKNOWN_PRICE)
        grid = float(import_price) if share > 0 else 0.0
        pv = max(0.0, float(export_price)) if share < 1 else 0.0
        unit = share * grid + (1.0 - share) * pv
        kwh = math.fsum((kwh, charge))
        value = math.fsum((value, charge * unit))
        if not math.isfinite(kwh) or not math.isfinite(value):
            return _unknown(state, REASON_UNKNOWN_PRICE)

    shortfall = state.shortfall_kwh
    if discharge > 0:
        if discharge >= kwh - _EPS:
            shortfall = math.fsum((shortfall, max(0.0, discharge - kwh)))
            kwh, value = 0.0, 0.0
        else:
            value = value * (kwh - discharge) / kwh
            kwh = kwh - discharge
    return replace(state, kwh_dc=kwh, value_eur=value, shortfall_kwh=shortfall)


def cost_per_available_kwh(
    state: InventoryState,
    round_trip_efficiency_percent: float | None,
    wear_eur_per_dc_kwh: float | None,
) -> CostPerKwh:
    """Average price / one-way efficiency + wear, per kWh available.

    Unknown (``None`` plus a reason) when the stock, the efficiency or the
    wear is unknown, never 0.
    """
    avg = average_price_eur_kwh(state)
    if avg.value is None:
        return avg
    rt = round_trip_efficiency_percent
    if not _finite(rt) or not 0 < float(rt) <= 100:
        return CostPerKwh(None, REASON_UNKNOWN_EFFICIENCY)
    if not _finite(wear_eur_per_dc_kwh) or float(wear_eur_per_dc_kwh) < 0:
        return CostPerKwh(None, REASON_UNKNOWN_WEAR)
    one_way = math.sqrt(float(rt) / 100.0)
    return CostPerKwh(avg.value / one_way + float(wear_eur_per_dc_kwh))
