"""Settlement of one charge cycle (pure, display and shadow only).

One cycle discharges ``discharged_dc_kwh`` out of the battery inventory and
holds the stock for ``hold_hours`` first. The result splits into:

* ``purchase_cost_eur``: original cost of the discharged kWh, drawn pro rata
  from the P-1882 buckets (``battery_inventory_buckets``); PV kWh cost 0;
* ``conversion_loss_eur``: gross value (kWh x price) minus the delivered value
  (kWh x ``accounting.stored_value_eur_kwh``, price x one-way efficiency);
* ``standby_kwh`` / ``standby_eur``: standby consumption over the hold
  (``standby_kw`` x ``hold_hours``) and the purchase cost of those lost kWh,
  drawn from what is left in the buckets;
* ``wear_eur``: wear per discharged DC kWh;
* ``net_yield_eur``: gross value - purchase - conversion loss - standby - wear.

Wear split: ``hold_settlement`` already deducts wear in both legs of a hold
decision. Here wear is counted once, on the discharged kWh, so a caller must
not add a hold settlement figure on top of this net yield.

The missed export value of PV kWh is reported separately and never enters any
component. A missing input gives that component ``None`` with a reason, and the
net yield ``None`` with a reason, never 0. A zero hold time is a known zero
standby. No I/O, no Home Assistant, no storage, never raises.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from .accounting import stored_value_eur_kwh
from .battery_inventory_buckets import BucketState, draw, standby_loss

REASON_NO_DISCHARGE_KWH: Final = "no_discharge_kwh"
REASON_NO_PRICE: Final = "no_price"
REASON_NO_EFFICIENCY: Final = "no_efficiency"
REASON_NO_STANDBY: Final = "no_standby"
REASON_NO_WEAR: Final = "no_wear"
REASON_INVENTORY_EMPTY: Final = "inventory_empty"
REASON_INVENTORY_SHORT: Final = "inventory_short"
REASON_INCOMPLETE: Final = "incomplete_components"


@dataclass(frozen=True)
class CycleSettlement:
    """Components of one cycle; each is a figure or ``None`` with a reason."""

    purchase_cost_eur: float | None
    purchase_cost_reason: str | None
    missed_export_eur: float | None
    missed_export_reason: str | None
    conversion_loss_eur: float | None
    conversion_loss_reason: str | None
    standby_kwh: float | None
    standby_eur: float | None
    standby_reason: str | None
    wear_eur: float | None
    wear_reason: str | None
    gross_value_eur: float | None
    net_yield_eur: float | None
    net_yield_reason: str | None
    remaining: BucketState


def _ok(x: object, *, non_negative: bool = True) -> bool:
    return (
        isinstance(x, (int, float))
        and not isinstance(x, bool)
        and math.isfinite(float(x))
        and (not non_negative or float(x) >= 0)
    )


def settle_cycle(
    state: BucketState,
    discharged_dc_kwh: float | None,
    discharge_price_eur_kwh: float | None,
    round_trip_efficiency_percent: float | None,
    standby_kw: float | None,
    hold_hours: float | None,
    wear_eur_per_dc_kwh: float | None,
) -> CycleSettlement:
    """Settle one cycle against the bucket state; see the module docstring."""
    kwh_ok = _ok(discharged_dc_kwh)
    price_ok = _ok(discharge_price_eur_kwh, non_negative=False)
    eff_ok = (
        _ok(round_trip_efficiency_percent)
        and float(
            round_trip_efficiency_percent  # type: ignore[arg-type]
        )
        > 0
    )

    # Purchase cost (and the separate missed export value).
    cost: float | None = None
    missed: float | None = None
    cost_reason: str | None = REASON_NO_DISCHARGE_KWH
    missed_reason: str | None = REASON_NO_DISCHARGE_KWH
    after = state
    if kwh_ok:
        res = draw(state, discharged_dc_kwh)
        after = res.state
        short = after.shortfall_kwh - state.shortfall_kwh > 1e-9
        # ``res.reason`` can belong to the missed export value (unknown PV
        # price) while the cost is known, so key the cost off ``cost_eur``.
        if res.cost_eur is None:
            cost, cost_reason = None, res.reason or REASON_INVENTORY_EMPTY
        elif short:
            # The discharge exceeds the stock: the cost covers fewer kWh.
            cost, cost_reason = None, REASON_INVENTORY_SHORT
        else:
            cost, cost_reason = res.cost_eur, None
        if res.missed_export_eur is None:
            missed_reason = (
                state.missed_export_unknown_reason
                or res.reason
                or REASON_INVENTORY_EMPTY
            )
        elif short:
            missed, missed_reason = None, REASON_INVENTORY_SHORT
        else:
            missed, missed_reason = res.missed_export_eur, None

    # Conversion loss: gross value minus the delivered (efficiency-adjusted) value.
    gross: float | None = None
    loss: float | None = None
    loss_reason: str | None = None
    if not kwh_ok:
        loss_reason = REASON_NO_DISCHARGE_KWH
    elif not price_ok:
        loss_reason = REASON_NO_PRICE
    elif not eff_ok:
        loss_reason = REASON_NO_EFFICIENCY
    else:
        kwh = float(discharged_dc_kwh)  # type: ignore[arg-type]
        price = float(discharge_price_eur_kwh)  # type: ignore[arg-type]
        gross = kwh * price
        delivered = kwh * stored_value_eur_kwh(
            price, round_trip_efficiency_percent, None
        )
        loss = gross - delivered
    if gross is None and kwh_ok and price_ok:
        gross = float(discharged_dc_kwh) * float(discharge_price_eur_kwh)  # type: ignore[arg-type]

    # Standby: known zero for a zero hold time, else purchase cost of the lost kWh.
    sb_kwh: float | None = None
    sb_eur: float | None = None
    sb_reason: str | None = None
    if not (_ok(standby_kw) and _ok(hold_hours)):
        sb_reason = REASON_NO_STANDBY
    else:
        sb_kwh = float(standby_kw) * float(hold_hours)  # type: ignore[arg-type]
        if sb_kwh == 0:
            sb_eur = 0.0
        elif not kwh_ok:
            sb_reason = REASON_NO_DISCHARGE_KWH
        else:
            sres = standby_loss(after, sb_kwh)
            if sres.cost_eur is None:
                sb_reason = sres.reason or REASON_INVENTORY_EMPTY
            elif sres.state.shortfall_kwh - after.shortfall_kwh > 1e-9:
                sb_reason = REASON_INVENTORY_SHORT
            else:
                sb_eur = sres.cost_eur
                after = sres.state

    # Wear, counted once on the discharged kWh.
    wear: float | None = None
    wear_reason: str | None = None
    if not _ok(wear_eur_per_dc_kwh):
        wear_reason = REASON_NO_WEAR
    elif not kwh_ok:
        wear_reason = REASON_NO_DISCHARGE_KWH
    else:
        wear = float(wear_eur_per_dc_kwh) * float(discharged_dc_kwh)  # type: ignore[arg-type]

    parts = (cost, loss, sb_eur, wear)
    net: float | None = None
    net_reason: str | None = None
    if gross is None or any(p is None for p in parts):
        net_reason = REASON_INCOMPLETE
        for r in (loss_reason, cost_reason, sb_reason, wear_reason):
            if r is not None:
                net_reason = r
                break
        if gross is None and net_reason == REASON_INCOMPLETE:
            net_reason = REASON_NO_PRICE
    else:
        net = gross - cost - loss - sb_eur - wear  # type: ignore[operator]

    return CycleSettlement(
        purchase_cost_eur=cost,
        purchase_cost_reason=None if cost is not None else cost_reason,
        missed_export_eur=missed,
        missed_export_reason=None if missed is not None else missed_reason,
        conversion_loss_eur=loss,
        conversion_loss_reason=loss_reason,
        standby_kwh=sb_kwh,
        standby_eur=sb_eur,
        standby_reason=sb_reason,
        wear_eur=wear,
        wear_reason=wear_reason,
        gross_value_eur=gross,
        net_yield_eur=net,
        net_yield_reason=net_reason,
        remaining=after,
    )


#: A cycle is not needed when no quarter within this many hours of its start
#: paid more than charge price + margin + wear (the hours are the "N").
UNNECESSARY_WINDOW_HOURS: Final = 6.0
#: Required premium (EUR per kWh) of the discharge price over charge price + wear.
UNNECESSARY_MARGIN_EUR_KWH: Final = 0.01
#: A cycle that discharged less than this share of its charge ends below the
#: inventory threshold: the unsold remainder is flagged.
UNNECESSARY_INVENTORY_SHARE: Final = 0.5

UNNECESSARY_NO_PROFIT: Final = "no_profitable_discharge"
UNNECESSARY_INVENTORY: Final = "inventory_below_threshold"
UNNECESSARY_NO_CYCLES: Final = "no_cycles"
UNNECESSARY_NO_WEAR: Final = "no_wear"


@dataclass(frozen=True)
class UnnecessaryCycles:
    """Flagged cycles of one day: a signal with reasons, never a penalty."""

    count: int
    kwh: float
    eur: float
    reasons: tuple[str, ...]
    skipped: int


def _when(value: object) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def flag_unnecessary_cycles(
    cycles: Iterable[Mapping[str, Any]] | None,
    prices: Iterable[tuple[Any, float | None]] | None,
    wear_eur_per_dc_kwh: float | None,
) -> tuple[UnnecessaryCycles | None, str | None]:
    """Flag the cycles of a day that were not needed (pure, record only).

    ``cycles`` are the stored cycle details (``start``, ``end``,
    ``charged_kwh``, ``discharged_kwh``); ``prices`` the day's
    ``(quarter_start ISO, EUR/kWh)`` path. The charge price is the price of the
    quarter holding the cycle start; the best discharge price is the highest
    price of the quarters starting within ``UNNECESSARY_WINDOW_HOURS`` of the
    start. A cycle is flagged when that best price is not above charge price +
    ``UNNECESSARY_MARGIN_EUR_KWH`` + wear (all charged kWh), or, when it is, when
    it discharged less than ``UNNECESSARY_INVENTORY_SHARE`` of its charge (the
    unsold remainder). EUR = flagged kWh x max(0, charge price + wear - best
    price). A cycle without charged kWh or price is counted in ``skipped``,
    never flagged. Returns ``(None, reason)`` without cycles or wear.
    """
    cycle_list = [c for c in (cycles or ()) if isinstance(c, Mapping)]
    if not cycle_list:
        return None, UNNECESSARY_NO_CYCLES
    if not _ok(wear_eur_per_dc_kwh):
        return None, UNNECESSARY_NO_WEAR
    wear = float(wear_eur_per_dc_kwh)  # type: ignore[arg-type]
    path: list[tuple[datetime, float]] = []
    for start, price in prices or ():
        moment = _when(start)
        if moment is not None and _ok(price, non_negative=False):
            path.append((moment, float(price)))  # type: ignore[arg-type]
    path.sort(key=lambda p: p[0])
    quarter = timedelta(minutes=15)
    count = skipped = 0
    kwh = eur = 0.0
    reasons: list[str] = []
    for cycle in cycle_list:
        begin = _when(cycle.get("start"))
        charged = cycle.get("charged_kwh")
        discharged = cycle.get("discharged_kwh")
        if (
            begin is None
            or not _ok(charged)
            or not _ok(discharged)
            or float(charged) <= 0
        ):
            skipped += 1
            continue
        charge_price = next((p for t, p in path if t <= begin < t + quarter), None)
        horizon = begin + timedelta(hours=UNNECESSARY_WINDOW_HOURS)
        window = [p for t, p in path if begin - quarter < t <= horizon]
        if charge_price is None or not window:
            skipped += 1
            continue
        best = max(window)
        if best <= charge_price + UNNECESSARY_MARGIN_EUR_KWH + wear:
            flagged, why = float(charged), UNNECESSARY_NO_PROFIT
        elif float(discharged) < UNNECESSARY_INVENTORY_SHARE * float(charged):
            flagged = float(charged) - float(discharged)
            why = UNNECESSARY_INVENTORY
        else:
            continue
        count += 1
        kwh += flagged
        eur += flagged * max(0.0, charge_price + wear - best)
        if why not in reasons:
            reasons.append(why)
    return (
        UnnecessaryCycles(count, round(kwh, 6), round(eur, 6), tuple(reasons), skipped),
        None,
    )
