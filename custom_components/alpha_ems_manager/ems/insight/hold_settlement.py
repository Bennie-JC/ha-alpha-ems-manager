"""Settlement of one hold decision against realised prices (pure, shadow).

A hold keeps ``hold_kwh`` of DC energy in the battery from ``start_quarter`` to
``end_quarter`` instead of discharging it at once. Afterwards the decision is
settled against the realised export prices per quarter:

* ``realised_eur``: value of discharging the kWh at the end quarter's price;
* ``counterfactual_eur``: value of discharging them at the start quarter's price;
* ``settlement_eur``: realised minus counterfactual (positive: holding paid).

The kWh valued is ``settled_kwh = min(hold_kwh, max_dischargeable_kwh)``: only
the energy that could physically be discharged inside the hold window (the cap
is optional; without it ``settled_kwh`` is ``hold_kwh``). The result is a
valuation at the price difference of the settled volume, not a cash flow
(``cash`` is always ``False``). It is a price comparison between the start and
the end quarter (``basis`` ``price_comparison``), not a measurement of lost
energy. The measured leak of
the window is shown beside it: ``leak_kwh`` (DC) and ``leak_eur_indicative``
(each leaking quarter's kWh at its export price, no efficiency conversion).
Schema 4 adds ``missed_hold_kwh`` and ``missed_hold_eur_indicative``: the
measured discharge of hold-planned quarters in which a command WAS written
(the ``hold_discharge_commanded`` record), valued per quarter at
``kwh * (recharge_price - price * round_trip / 100)``; ``missed_hold_reason``
names why they are ``None``. Display and diagnostics only.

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
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, Final

from .accounting import stored_value_eur_kwh

SCHEMA: Final = 4
#: Older stored schemas that still decode (``settled_kwh`` and ``cash`` read
#: ``None`` before schema 3, the leak fields before schema 2, the missed-hold
#: fields before schema 4).
_READABLE_SCHEMAS: Final = (1, 2, 3, 4)
#: Schemas that store the leak fields.
_LEAK_SCHEMAS: Final = (2, 3, 4)
#: Schemas that store ``settled_kwh`` and ``cash``.
_CASH_SCHEMAS: Final = (3, 4)
#: Schemas that store the missed-hold fields.
_MISSED_SCHEMAS: Final = (4,)
BASIS_PRICE_COMPARISON: Final = "price_comparison"
MAX_REASON_CHARS: Final = 48

REASON_NO_HOLD_KWH: Final = "no_hold_kwh"
REASON_NO_SOC: Final = "no_soc"
REASON_NO_START_PRICE: Final = "no_start_price"
REASON_NO_END_PRICE: Final = "no_end_price"
REASON_NO_EFFICIENCY: Final = "no_efficiency"
REASON_NO_WEAR: Final = "no_wear"
REASON_NO_LEAK_PRICE: Final = "no_price"
#: Early-end counterfactual reasons (``early_end_reason``).
REASON_NOT_EARLY: Final = "not_early"
REASON_NO_PLANNED_END: Final = "no_planned_end"
#: Why no physical cap was applied (the settlement is then uncapped).
CAP_NO_WINDOW: Final = "cap_no_window"
CAP_NO_LOAD: Final = "cap_no_load"
CAP_NO_DISCHARGE_POWER: Final = "cap_no_discharge_power"
CAP_NO_EXPORT_LIMIT: Final = "cap_no_export_limit"
_QUARTER_H: Final = 0.25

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
    "basis",
    "leak_kwh",
    "leak_eur_indicative",
    "leak_reason",
    "settled_kwh",
    "cash",
    "missed_hold_kwh",
    "missed_hold_eur_indicative",
    "missed_hold_reason",
    "planned_end",
    "actual_end",
    "early_end_missed_eur",
    "early_end_reason",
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
    #: End quarter of the contiguous HOLD run of the issued plan (record only);
    #: ``None`` when the plan rows were unavailable or the record is older.
    planned_end: str | None = None


@dataclass(frozen=True)
class HoldSettlement:
    """Settled hold; the euro figures are ``None`` when ``reason`` is set."""

    decision: HoldDecision
    realised_eur: float | None
    counterfactual_eur: float | None
    settlement_eur: float | None
    reason: str | None = None
    #: Measured hold leak of the window (DC kWh, EUR at export prices); ``None``
    #: with ``leak_reason`` when not known, never 0 for unknown.
    leak_kwh: float | None = None
    leak_eur_indicative: float | None = None
    leak_reason: str | None = None
    #: DC kWh actually valued: ``min(hold_kwh, cap)``; ``cash`` is always False
    #: (a valuation); both ``None`` when decoded from a schema before 3.
    settled_kwh: float | None = None
    cash: bool | None = False
    #: Measured discharge of hold-planned quarters with a written command (DC
    #: kWh, indicative EUR); ``None`` with ``missed_hold_reason`` when unknown.
    missed_hold_kwh: float | None = None
    missed_hold_eur_indicative: float | None = None
    missed_hold_reason: str | None = None
    #: Estimate of the EUR missed by ending early: the settlement as if the hold
    #: had run to ``decision.planned_end``, minus ``settlement_eur`` (same prices,
    #: wear, efficiency and cap). 0.0 with ``not_early``; ``None`` with a reason.
    early_end_missed_eur: float | None = None
    early_end_reason: str | None = None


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
    *,
    max_dischargeable_kwh: float | None = None,
) -> HoldSettlement:
    """Settle ``decision`` against the realised export price per quarter key.

    ``max_dischargeable_kwh`` (DC) caps the valued volume; ``None``, non-finite
    or negative means unknown and leaves the volume uncapped.
    """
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

    cap = _num(max_dischargeable_kwh)
    settled = kwh if cap is None or cap < 0 else min(kwh, cap)

    def leg(price: float) -> float:
        return settled * (stored_value_eur_kwh(price, rt, None) - wear)

    realised, counter = leg(end), leg(start)
    return HoldSettlement(
        decision,
        round(realised, _DECIMALS),
        round(counter, _DECIMALS),
        round(realised - counter, _DECIMALS),
        settled_kwh=settled,
    )


def with_early_end(
    settlement: HoldSettlement,
    quarter_prices: Mapping[str, float],
    wear_eur_per_dc_kwh: float | None,
    round_trip_efficiency_percent: float | None,
) -> HoldSettlement:
    """``settlement`` with the early-end counterfactual (an estimate, record only).

    The counterfactual re-settles the same hold with ``end_quarter`` moved to
    ``planned_end`` and the volume capped at the settlement's ``settled_kwh``.
    """
    d = settlement.decision
    if not isinstance(d.planned_end, str):
        return replace(settlement, early_end_reason=REASON_NO_PLANNED_END)
    if d.planned_end <= d.end_quarter:
        return replace(
            settlement, early_end_missed_eur=0.0, early_end_reason=REASON_NOT_EARLY
        )
    if settlement.settlement_eur is None:
        return replace(
            settlement, early_end_reason=(settlement.reason or REASON_NO_END_PRICE)
        )
    later = settle_hold(
        replace(d, end_quarter=d.planned_end),
        quarter_prices,
        wear_eur_per_dc_kwh,
        round_trip_efficiency_percent,
        max_dischargeable_kwh=settlement.settled_kwh,
    )
    if later.settlement_eur is None:
        return replace(settlement, early_end_reason=later.reason)
    return replace(
        settlement,
        early_end_missed_eur=round(
            later.settlement_eur - settlement.settlement_eur, _DECIMALS
        ),
    )


def dischargeable_cap_kwh(
    start_quarter: str,
    end_quarter: str,
    load_kwh_by_quarter: Mapping[str, Any],
    max_discharge_kw: float | None,
    export_limit_kw: float | None,
) -> tuple[float | None, str | None]:
    """Energy that could physically leave the battery in the hold window.

    The sum over the quarters in [``start_quarter``, ``end_quarter``) of
    ``min(max discharge power, house load + export limit) * quarter length``
    (a power-times-time cap; conversion losses are not modelled). The load is
    the house load per quarter in kWh keyed by the quarter's ISO start. Any
    unknown input gives ``(None, reason)``: no cap, never an invented zero.
    Pure, never raises.
    """
    try:
        start = datetime.fromisoformat(start_quarter)
        end = datetime.fromisoformat(end_quarter)
    except (TypeError, ValueError):
        return None, CAP_NO_WINDOW
    if end <= start:
        return None, CAP_NO_WINDOW
    power = _num(max_discharge_kw)
    if power is None or power < 0:
        return None, CAP_NO_DISCHARGE_POWER
    limit = _num(export_limit_kw)
    if limit is None or limit < 0:
        return None, CAP_NO_EXPORT_LIMIT
    parts: list[float] = []
    slot = start
    while slot < end and len(parts) <= 4 * 24 * 3:
        load = _num(load_kwh_by_quarter.get(slot.isoformat()))
        if load is None or load < 0:
            return None, CAP_NO_LOAD
        parts.append(min(power * _QUARTER_H, load + limit * _QUARTER_H))
        slot += timedelta(minutes=15)
    return round(math.fsum(parts), _DECIMALS), None


def with_leak(
    settlement: HoldSettlement,
    leaks: Iterable[tuple[str, float]] | None,
    export_prices: Mapping[str, Any],
    reason: str | None = None,
) -> HoldSettlement:
    """``settlement`` with the leak fields filled from the window's leaks.

    ``leaks`` are ``(quarter_key, kwh_lost)`` of a complete window (empty: no
    quarter leaked, 0 kWh and 0 EUR); ``None`` means the window is not known and
    ``reason`` names why. A leaking quarter without an export price gives
    ``None`` euro with ``no_price``. The settlement figures stay untouched.
    """
    if leaks is None:
        return replace(
            settlement,
            leak_kwh=None,
            leak_eur_indicative=None,
            leak_reason=(reason or "")[:MAX_REASON_CHARS] or None,
        )
    pairs = [(k, _num(v)) for k, v in leaks]
    if any(v is None for _k, v in pairs):
        return replace(settlement, leak_reason="no_leak_kwh")
    kwh = round(math.fsum(v for _k, v in pairs if v is not None), _DECIMALS)
    eur_parts = [(_price(export_prices, k), v) for k, v in pairs]
    if any(p is None for p, _v in eur_parts):
        return replace(
            settlement,
            leak_kwh=kwh,
            leak_eur_indicative=None,
            leak_reason=REASON_NO_LEAK_PRICE,
        )
    eur = round(
        math.fsum(p * v for p, v in eur_parts if p is not None and v), _DECIMALS
    )
    return replace(settlement, leak_kwh=kwh, leak_eur_indicative=eur, leak_reason=None)


def with_missed_hold(
    settlement: HoldSettlement,
    quarters: Iterable[tuple[str, float, float | None]] | None,
    round_trip_efficiency_percent: float | None,
    reason: str | None = None,
    *,
    recharge_price_eur_kwh: float | None = None,
) -> HoldSettlement:
    """``settlement`` with the missed-hold fields filled.

    ``quarters`` are ``(quarter_key, kwh_lost, price_eur_kwh)`` of a complete
    window (empty: 0 kWh and 0 EUR); ``None`` means the window is not known and
    ``reason`` names why. Per quarter the value is
    ``kwh_lost * (recharge_price - price * rt / 100)``; a missing price,
    recharge price or efficiency gives ``None`` euro with a reason. The
    settlement and leak figures stay untouched.
    """
    if quarters is None:
        return replace(
            settlement,
            missed_hold_kwh=None,
            missed_hold_eur_indicative=None,
            missed_hold_reason=(reason or "")[:MAX_REASON_CHARS] or None,
        )
    rows = [(_num(k), _num(p)) for _key, k, p in quarters]
    if any(k is None for k, _p in rows):
        return replace(settlement, missed_hold_reason="no_missed_kwh")
    kwh = round(math.fsum(k for k, _p in rows if k is not None), _DECIMALS)
    rt = _num(round_trip_efficiency_percent)
    recharge = _num(recharge_price_eur_kwh)
    if not rows:
        eur_reason = None
    elif rt is None or rt <= 0:
        eur_reason = REASON_NO_EFFICIENCY
    elif recharge is None:
        eur_reason = REASON_NO_END_PRICE
    elif any(p is None for _k, p in rows):
        eur_reason = REASON_NO_LEAK_PRICE
    else:
        eur_reason = None
    if eur_reason is not None:
        return replace(
            settlement,
            missed_hold_kwh=kwh,
            missed_hold_eur_indicative=None,
            missed_hold_reason=eur_reason,
        )
    if not rows:
        return replace(
            settlement,
            missed_hold_kwh=kwh,
            missed_hold_eur_indicative=0.0,
            missed_hold_reason=None,
        )
    assert rt is not None and recharge is not None
    eur = round(
        math.fsum(
            k * (recharge - p * rt / 100.0)
            for k, p in rows
            if k is not None and p is not None
        ),
        _DECIMALS,
    )
    return replace(
        settlement,
        missed_hold_kwh=kwh,
        missed_hold_eur_indicative=eur,
        missed_hold_reason=None,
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
        "basis": BASIS_PRICE_COMPARISON,
        "leak_kwh": settlement.leak_kwh,
        "leak_eur_indicative": settlement.leak_eur_indicative,
        "leak_reason": (
            None
            if settlement.leak_reason is None
            else settlement.leak_reason[:MAX_REASON_CHARS]
        ),
        "settled_kwh": settlement.settled_kwh,
        "cash": False,
        "missed_hold_kwh": settlement.missed_hold_kwh,
        "missed_hold_eur_indicative": settlement.missed_hold_eur_indicative,
        "missed_hold_reason": (
            None
            if settlement.missed_hold_reason is None
            else settlement.missed_hold_reason[:MAX_REASON_CHARS]
        ),
        "planned_end": d.planned_end,
        "actual_end": d.end_quarter,
        "early_end_missed_eur": settlement.early_end_missed_eur,
        "early_end_reason": (
            None
            if settlement.early_end_reason is None
            else settlement.early_end_reason[:MAX_REASON_CHARS]
        ),
    }


def decode_settlement(raw: Any) -> HoldSettlement | None:
    """A stored dict as a settlement; ``None`` for a non-mapping or unknown schema.

    Schema 1 rows decode with the leak fields ``None``; schemas 1 and 2 with
    ``settled_kwh`` and ``cash`` ``None``; schemas 1 to 3 with the missed-hold
    fields ``None``.
    """
    if not isinstance(raw, Mapping) or raw.get("schema") not in _READABLE_SCHEMAS:
        return None
    start, end = raw.get("start_quarter"), raw.get("end_quarter")
    if not isinstance(start, str) or not isinstance(end, str):
        return None
    reason = raw.get("reason")
    schema = raw.get("schema")
    has_leak = schema in _LEAK_SCHEMAS
    leak_reason = raw.get("leak_reason") if has_leak else None
    has_cash = schema in _CASH_SCHEMAS
    has_missed = schema in _MISSED_SCHEMAS
    missed_reason = raw.get("missed_hold_reason") if has_missed else None
    decision = HoldDecision(
        start,
        end,
        _num(raw.get("soc_start_pct")),
        _num(raw.get("soc_end_pct")),
        _num(raw.get("hold_kwh")),
        raw.get("planned_end") if isinstance(raw.get("planned_end"), str) else None,
    )
    early_reason = raw.get("early_end_reason")
    return HoldSettlement(
        decision,
        _num(raw.get("realised_eur")),
        _num(raw.get("counterfactual_eur")),
        _num(raw.get("settlement_eur")),
        reason[:MAX_REASON_CHARS] if isinstance(reason, str) else None,
        _num(raw.get("leak_kwh")) if has_leak else None,
        _num(raw.get("leak_eur_indicative")) if has_leak else None,
        leak_reason[:MAX_REASON_CHARS] if isinstance(leak_reason, str) else None,
        _num(raw.get("settled_kwh")) if has_cash else None,
        (False if raw.get("cash") is False else None) if has_cash else None,
        _num(raw.get("missed_hold_kwh")) if has_missed else None,
        _num(raw.get("missed_hold_eur_indicative")) if has_missed else None,
        missed_reason[:MAX_REASON_CHARS] if isinstance(missed_reason, str) else None,
        _num(raw.get("early_end_missed_eur")),
        early_reason[:MAX_REASON_CHARS] if isinstance(early_reason, str) else None,
    )
