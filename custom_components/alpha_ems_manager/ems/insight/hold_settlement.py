"""Settlement of one hold decision against realised prices (pure, shadow).

A hold keeps ``hold_kwh`` of DC energy in the battery from ``start_quarter`` to
``end_quarter`` instead of discharging it at once. Afterwards the decision is
settled against the realised export prices per quarter:

* ``realised_eur``: value of discharging the kWh at the end quarter's price;
* ``counterfactual_eur``: value of discharging them at the start quarter's price;
* ``settlement_eur``: realised minus counterfactual (positive: holding paid).

Both legs use the finance day row's assumptions: ``accounting.
stored_value_eur_kwh`` (price floored at zero, times the one-way efficiency)
less the wear per discharged DC kWh. Incomplete data gives ``None`` and a reason
code of at most ``MAX_REASON_CHARS`` characters, never 0. ``hold_kwh`` is measured
above the active floor (the emergency reserve when set, else the physical floor);
rows sealed before that change measured from the physical floor and are not
comparable. Display and shadow
only: nothing here steers the inverter or the reserve. No I/O, never raises.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from .accounting import stored_value_eur_kwh

SCHEMA: Final = 1
MAX_REASON_CHARS: Final = 48

REASON_NO_HOLD_KWH: Final = "no_hold_kwh"
REASON_NO_SOC: Final = "no_soc"
REASON_NO_START_PRICE: Final = "no_start_price"
REASON_NO_END_PRICE: Final = "no_end_price"
REASON_NO_EFFICIENCY: Final = "no_efficiency"
REASON_NO_WEAR: Final = "no_wear"

FIELDS: Final = (
    "schema",
    "start_quarter",
    "end_quarter",
    "soc_start_pct",
    "soc_end_pct",
    "hold_kwh",
    "realised_eur",
    "counterfactual_eur",
    "settlement_eur",
    "reason",
)
_DECIMALS: Final = 6


@dataclass(frozen=True)
class HoldDecision:
    """One hold: quarter keys, SoC (percent) at both ends, held DC kWh."""

    start_quarter: str
    end_quarter: str
    soc_start_pct: float | None
    soc_end_pct: float | None
    hold_kwh: float | None


@dataclass(frozen=True)
class HoldSettlement:
    """Settled hold; the euro figures are ``None`` when ``reason`` is set."""

    decision: HoldDecision
    realised_eur: float | None
    counterfactual_eur: float | None
    settlement_eur: float | None
    reason: str | None = None


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _price(prices: Mapping[str, Any], key: str) -> float | None:
    return _num(prices.get(key)) if isinstance(prices, Mapping) else None


def _unsettled(decision: HoldDecision, reason: str) -> HoldSettlement:
    return HoldSettlement(decision, None, None, None, reason[:MAX_REASON_CHARS])


def settle_hold(
    decision: HoldDecision,
    quarter_prices: Mapping[str, float],
    wear_eur_per_dc_kwh: float | None,
    round_trip_efficiency_percent: float | None,
) -> HoldSettlement:
    """Settle ``decision`` against the realised export price per quarter key."""
    kwh = _num(decision.hold_kwh)
    if kwh is None or kwh < 0:
        return _unsettled(decision, REASON_NO_HOLD_KWH)
    if _num(decision.soc_start_pct) is None or _num(decision.soc_end_pct) is None:
        return _unsettled(decision, REASON_NO_SOC)
    wear = _num(wear_eur_per_dc_kwh)
    if wear is None:
        return _unsettled(decision, REASON_NO_WEAR)
    rt = _num(round_trip_efficiency_percent)
    if rt is None or rt <= 0:
        return _unsettled(decision, REASON_NO_EFFICIENCY)
    start = _price(quarter_prices, decision.start_quarter)
    if start is None:
        return _unsettled(decision, REASON_NO_START_PRICE)
    end = _price(quarter_prices, decision.end_quarter)
    if end is None:
        return _unsettled(decision, REASON_NO_END_PRICE)

    def leg(price: float) -> float:
        return kwh * (stored_value_eur_kwh(price, rt, None) - wear)

    realised, counter = leg(end), leg(start)
    return HoldSettlement(
        decision,
        round(realised, _DECIMALS),
        round(counter, _DECIMALS),
        round(realised - counter, _DECIMALS),
    )


def encode_settlement(settlement: HoldSettlement) -> dict[str, Any]:
    """The settlement as a compact dict with the fixed key set."""
    d = settlement.decision
    return {
        "schema": SCHEMA,
        "start_quarter": d.start_quarter,
        "end_quarter": d.end_quarter,
        "soc_start_pct": d.soc_start_pct,
        "soc_end_pct": d.soc_end_pct,
        "hold_kwh": d.hold_kwh,
        "realised_eur": settlement.realised_eur,
        "counterfactual_eur": settlement.counterfactual_eur,
        "settlement_eur": settlement.settlement_eur,
        "reason": (
            None if settlement.reason is None else settlement.reason[:MAX_REASON_CHARS]
        ),
    }


def decode_settlement(raw: Any) -> HoldSettlement | None:
    """A stored dict as a settlement; ``None`` for a non-mapping or other schema."""
    if not isinstance(raw, Mapping) or raw.get("schema") != SCHEMA:
        return None
    start, end = raw.get("start_quarter"), raw.get("end_quarter")
    if not isinstance(start, str) or not isinstance(end, str):
        return None
    reason = raw.get("reason")
    decision = HoldDecision(
        start,
        end,
        _num(raw.get("soc_start_pct")),
        _num(raw.get("soc_end_pct")),
        _num(raw.get("hold_kwh")),
    )
    return HoldSettlement(
        decision,
        _num(raw.get("realised_eur")),
        _num(raw.get("counterfactual_eur")),
        _num(raw.get("settlement_eur")),
        reason[:MAX_REASON_CHARS] if isinstance(reason, str) else None,
    )
