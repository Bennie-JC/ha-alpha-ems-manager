"""Battery content split into a grid bucket and an own-PV bucket (pure).

Builds on the average-cost ``InventoryState`` of ``charge_cost_inventory``.

* Grid bucket: kWh DC at the all-in import price as the EMS computes it.
* PV bucket: kWh DC at EUR 0 (own generation has no purchase cost).
* The missed export value of the PV kWh is a separate figure
  (``missed_export_eur``). It is never mixed into any cost or average.
* Discharge and standby loss draw from both buckets pro rata to their kWh.
* A missing price, flow or SoC step gives ``None`` plus a reason, never 0.
  The unknown cost state is sticky; the missed export value has its own
  unknown state and never affects the cost state.

Shadow and display use only. This is the purchase-value valuation
(``VALUATION_INVENTORY_AVERAGE_COST``); realised figures use the stored-value
rate of the day row (``VALUATION_STORED_VALUE_RATE``) and never read this module.
Pure: no I/O, no Home Assistant, no writers.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .charge_cost_inventory import (
    REASON_EMPTY,
    REASON_UNKNOWN_FLOW,
    REASON_UNKNOWN_PRICE,
    CostPerKwh,
    InventoryState,
    average_price_eur_kwh,
)

REASON_UNKNOWN_SOC_STEP = "unknown_soc_step"

_EPS = 1e-9


#: Ids of the two valuations, named per figure in the diagnostics
#: ``valuation_basis`` block. Purchase value (shadow) versus stored value
#: (realised accounting): never mixed and never added together.
VALUATION_INVENTORY_AVERAGE_COST = "inventory_average_cost"
VALUATION_STORED_VALUE_RATE = "stored_value_rate"


@dataclass(frozen=True)
class BucketState:
    """Grid bucket, PV bucket and the separately kept missed export value."""

    grid: InventoryState = field(default_factory=InventoryState)
    pv_kwh_dc: float = 0.0
    missed_export_eur: float = 0.0
    missed_export_unknown_reason: str | None = None
    unknown_reason: str | None = None
    shortfall_kwh: float = 0.0

    @property
    def is_unknown(self) -> bool:
        return self.unknown_reason is not None

    @property
    def total_kwh_dc(self) -> float:
        return self.grid.kwh_dc + self.pv_kwh_dc


@dataclass(frozen=True)
class DrawResult:
    """What one draw took out; figures are ``None`` with a reason if unknown."""

    state: BucketState
    grid_kwh: float | None
    pv_kwh: float | None
    cost_eur: float | None
    missed_export_eur: float | None
    reason: str | None = None


def _finite(x: object) -> bool:
    return (
        isinstance(x, (int, float))
        and not isinstance(x, bool)
        and math.isfinite(float(x))
    )


def _lost(state: BucketState, reason: str) -> BucketState:
    return BucketState(
        unknown_reason=state.unknown_reason or reason,
        missed_export_unknown_reason=state.missed_export_unknown_reason,
        missed_export_eur=state.missed_export_eur,
    )


def add_grid(
    state: BucketState, kwh_dc: float | None, import_price: float | None
) -> BucketState:
    """Book grid-charged kWh at the all-in import price."""
    if state.is_unknown:
        return state
    if not _finite(kwh_dc) or float(kwh_dc) < 0:
        return _lost(state, REASON_UNKNOWN_FLOW)
    kwh = float(kwh_dc)
    if kwh == 0:
        return state
    if not _finite(import_price):
        return _lost(state, REASON_UNKNOWN_PRICE)
    new_kwh = math.fsum((state.grid.kwh_dc, kwh))
    new_value = math.fsum((state.grid.value_eur, kwh * float(import_price)))
    if not math.isfinite(new_kwh) or not math.isfinite(new_value):
        return _lost(state, REASON_UNKNOWN_PRICE)
    grid = InventoryState(new_kwh, new_value, None, state.grid.shortfall_kwh)
    return BucketState(
        grid,
        state.pv_kwh_dc,
        state.missed_export_eur,
        state.missed_export_unknown_reason,
        None,
        state.shortfall_kwh,
    )


def add_pv(
    state: BucketState, kwh_dc: float | None, export_price: float | None
) -> BucketState:
    """Book PV-charged kWh at EUR 0; record the missed export value apart.

    The missed export value is ``kwh x max(0, export_price)``. A missing
    export price makes only that figure unknown; the cost state is unchanged.
    """
    if state.is_unknown:
        return state
    if not _finite(kwh_dc) or float(kwh_dc) < 0:
        return _lost(state, REASON_UNKNOWN_FLOW)
    kwh = float(kwh_dc)
    if kwh == 0:
        return state
    new_pv = math.fsum((state.pv_kwh_dc, kwh))
    if not math.isfinite(new_pv):
        return _lost(state, REASON_UNKNOWN_FLOW)
    missed = state.missed_export_eur
    reason = state.missed_export_unknown_reason
    if reason is None:
        if _finite(export_price):
            missed = math.fsum((missed, kwh * max(0.0, float(export_price))))
        else:
            missed, reason = 0.0, REASON_UNKNOWN_PRICE
    return BucketState(
        state.grid,
        new_pv,
        missed,
        reason,
        None,
        state.shortfall_kwh,
    )


def draw(state: BucketState, kwh_dc: float | None) -> DrawResult:
    """Take kWh out of both buckets pro rata to their kWh.

    The cost drawn is exactly the grid bucket cost drawn (PV costs 0). The
    average price of the remaining grid bucket does not change. A request
    above the content empties both buckets and adds the rest as shortfall.
    """
    if state.is_unknown:
        return DrawResult(state, None, None, None, None, state.unknown_reason)
    if not _finite(kwh_dc) or float(kwh_dc) < 0:
        lost = _lost(state, REASON_UNKNOWN_FLOW)
        return DrawResult(lost, None, None, None, None, REASON_UNKNOWN_FLOW)
    want = float(kwh_dc)
    total = state.total_kwh_dc
    missed_known = state.missed_export_unknown_reason is None
    if want <= 0:
        return DrawResult(state, 0.0, 0.0, 0.0, 0.0 if missed_known else None)
    if total <= _EPS:
        new = BucketState(
            grid=InventoryState(0.0, 0.0, None, state.grid.shortfall_kwh),
            missed_export_unknown_reason=state.missed_export_unknown_reason,
            shortfall_kwh=math.fsum((state.shortfall_kwh, want)),
        )
        return DrawResult(
            new, 0.0, 0.0, 0.0, 0.0 if missed_known else None, REASON_EMPTY
        )
    taken = min(want, total)
    shortfall = math.fsum((state.shortfall_kwh, want - taken))
    if taken >= total - _EPS:
        frac = 1.0
    else:
        frac = taken / total
    grid_take = state.grid.kwh_dc * frac
    pv_take = state.pv_kwh_dc * frac
    cost = state.grid.value_eur * frac
    missed_take = state.missed_export_eur * frac
    if frac == 1.0:
        grid_left = InventoryState(0.0, 0.0, None, state.grid.shortfall_kwh)
        pv_left, missed_left = 0.0, 0.0
    else:
        grid_left = InventoryState(
            state.grid.kwh_dc - grid_take,
            state.grid.value_eur - cost,
            None,
            state.grid.shortfall_kwh,
        )
        pv_left = state.pv_kwh_dc - pv_take
        missed_left = state.missed_export_eur - missed_take
    new = BucketState(
        grid_left,
        pv_left,
        missed_left,
        state.missed_export_unknown_reason,
        None,
        shortfall,
    )
    return DrawResult(
        new,
        grid_take,
        pv_take,
        cost,
        missed_take if missed_known else None,
        None if missed_known else state.missed_export_unknown_reason,
    )


def standby_loss(state: BucketState, loss_kwh_dc: float | None) -> DrawResult:
    """Standby loss draws from both buckets pro rata, like a discharge.

    An unknown loss (for example an unknown SoC step) is unknown, never 0.
    """
    if not _finite(loss_kwh_dc):
        if state.is_unknown:
            return DrawResult(state, None, None, None, None, state.unknown_reason)
        lost = _lost(state, REASON_UNKNOWN_SOC_STEP)
        return DrawResult(lost, None, None, None, None, REASON_UNKNOWN_SOC_STEP)
    return draw(state, loss_kwh_dc)


def grid_average_price_eur_kwh(state: BucketState) -> CostPerKwh:
    """Average cost of the grid bucket alone (PV kWh do not dilute it)."""
    if state.is_unknown:
        return CostPerKwh(None, state.unknown_reason)
    return average_price_eur_kwh(state.grid)


def blended_average_price_eur_kwh(state: BucketState) -> CostPerKwh:
    """Average cost over both buckets (PV kWh count at EUR 0)."""
    if state.is_unknown:
        return CostPerKwh(None, state.unknown_reason)
    if state.total_kwh_dc <= _EPS:
        return CostPerKwh(None, REASON_EMPTY)
    return CostPerKwh(state.grid.value_eur / state.total_kwh_dc)


def missed_export_value_eur(state: BucketState) -> CostPerKwh:
    """Missed export value of the PV kWh in stock (value + reason if unknown)."""
    if state.missed_export_unknown_reason is not None:
        return CostPerKwh(None, state.missed_export_unknown_reason)
    return CostPerKwh(state.missed_export_eur)
