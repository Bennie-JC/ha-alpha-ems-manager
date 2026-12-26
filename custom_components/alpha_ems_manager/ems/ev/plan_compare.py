"""Planned versus actual figures of a closed EV charge session (pure, shadow).

No Home Assistant imports and no writes: it only compares the plan snapshot
kept on ``ChargeSession.plan`` with the figures of the session record.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any, Final

from ..insight.ev_metrics import (
    UNKNOWN_NO_PLAN,
    actual_session_charge_basis,
    price_plan_kw,
)
from .const import HEALTH_OK

PLAN_KEYS: Final = (
    "kwh",
    "avg_kw",
    "max_kw",
    "start",
    "end",
    "duration_min",
    "cost_eur",
    "kwh_per_pct",
    "kwh_per_pct_source",
    "plan_source",
    "unknown_reason",
)
#: Key of the frozen per-quarter plan inside the session's plan dict, and its cap.
START_PLAN_KEY: Final = "start_plan"
MAX_START_PLAN_QUARTERS: Final = 96
_NUMBERS: Final = ("kwh", "avg_kw", "max_kw", "duration_min", "cost_eur", "kwh_per_pct")
_TIMES: Final = ("start", "end")
_TEXTS: Final = ("kwh_per_pct_source", "plan_source", "unknown_reason")

#: Smallest SoC gain (points) for a usable actual kWh per SoC point.
MIN_SOC_GAIN_PCT: Final = 10.0

REASON_NO_PLAN: Final = UNKNOWN_NO_PLAN
REASON_NO_ACTUAL: Final = "no_actual"
REASON_SOC_GAIN_TOO_SMALL: Final = "soc_gain_too_small"


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def _time(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return None
    return value


def plan_snapshot_from_side(
    side_kw: Sequence[float] | None,
    prices: Sequence[float | None] | None,
    quarter_start: datetime,
    need_kwh_per_pct: float | None,
    source: str | None,
    step_hours: float = 0.25,
) -> dict[str, Any]:
    """The ``PLAN_KEYS`` dict of a shadow side plan (grid-side kW per quarter).

    Pure. Quarter ``i`` starts at ``quarter_start + i * step_hours``; it is
    planned when ``side_kw[i] > 0``. ``duration_min`` counts charging time only
    (gaps are not counted). A planned quarter without a finite price makes only
    ``cost_eur`` unknown (``no_price``); an empty or all-zero plan makes every
    figure ``None`` (``no_plan``). Never 0 for an unknown figure.
    """
    out: dict[str, Any] = dict.fromkeys(PLAN_KEYS)
    out["plan_source"] = "side"
    out["kwh_per_pct_source"] = source if isinstance(source, str) and source else None
    if (
        isinstance(need_kwh_per_pct, (int, float))
        and not isinstance(need_kwh_per_pct, bool)
        and math.isfinite(need_kwh_per_pct)
        and need_kwh_per_pct > 0
    ):
        out["kwh_per_pct"] = float(need_kwh_per_pct)
    try:
        kw = [float(v) for v in side_kw or ()]
        ok = math.isfinite(step_hours) and step_hours > 0
    except (TypeError, ValueError):
        kw, ok = [], False
    planned = [i for i, v in enumerate(kw) if math.isfinite(v) and v > 0]
    if not ok or not planned:
        out["unknown_reason"] = UNKNOWN_NO_PLAN
        return out
    step = timedelta(hours=step_hours)
    kwh = sum(kw[i] for i in planned) * step_hours
    out.update(
        kwh=round(kwh, 4),
        max_kw=max(kw[i] for i in planned),
        avg_kw=round(kwh / (len(planned) * step_hours), 4),
        start=(quarter_start + planned[0] * step).isoformat(),
        end=(quarter_start + (planned[-1] + 1) * step).isoformat(),
        duration_min=round(len(planned) * step_hours * 60, 4),
    )
    priced = price_plan_kw(
        [kw[i] if i in planned else 0.0 for i in range(len(kw))], prices, step_hours
    )
    out["cost_eur"] = priced["cost_eur"]
    out["unknown_reason"] = priced["unknown_reason"]
    return out


def start_plan_from_side(
    side_kw: Sequence[float] | None,
    prices: Sequence[float | None] | None,
    quarter_start: datetime,
    step_hours: float = 0.25,
) -> list[dict[str, Any]] | None:
    """The per-quarter start plan: ``{"slot", "kwh", "price"}`` per quarter; pure.

    Quarter ``i`` starts at ``quarter_start + i * step_hours`` and holds
    ``side_kw[i] * step_hours`` kWh; an unknown price is ``None``. Cut to
    ``MAX_START_PLAN_QUARTERS``; ``None`` when there is nothing usable.
    """
    try:
        if not math.isfinite(step_hours) or step_hours <= 0:
            return None
        kw = [float(v) for v in side_kw or ()][:MAX_START_PLAN_QUARTERS]
    except (TypeError, ValueError):
        return None
    step = timedelta(hours=step_hours)
    # The plan is made at ``now``: its first quarter is the one containing it.
    quarter_start = quarter_start.replace(
        minute=quarter_start.minute - quarter_start.minute % 15,
        second=0,
        microsecond=0,
    )
    out: list[dict[str, Any]] = []
    for i, value in enumerate(kw):
        if not math.isfinite(value) or value < 0:
            continue
        price = _price_at(prices, i)
        out.append(
            {
                "slot": (quarter_start + i * step).isoformat(),
                "kwh": round(value * step_hours, 4),
                "price": price,
            }
        )
    return out or None


def _price_at(prices: Sequence[float | None] | None, index: int) -> float | None:
    try:
        value = prices[index] if prices is not None and index < len(prices) else None
    except (TypeError, IndexError):
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def sanitize_start_plan(raw: Any) -> list[dict[str, Any]] | None:
    """A validated start plan (capped, plain numbers), or ``None`` when unusable."""
    if not isinstance(raw, (list, tuple)):
        return None
    out: list[dict[str, Any]] = []
    for item in raw[:MAX_START_PLAN_QUARTERS]:
        if not isinstance(item, Mapping) or _time(item.get("slot")) is None:
            continue
        kwh = _number(item.get("kwh"))
        if kwh is None:
            continue
        out.append(
            {
                "slot": item["slot"],
                "kwh": kwh,
                "price": _price_at([item.get("price")], 0),
            }
        )
    return out or None


def start_plan_kwh(plan: Any, slot: datetime) -> float | None:
    """The ``kwh`` of the start-plan entry for ``slot``; ``None`` without one.

    Never 0 for an unknown figure: no plan, or no entry for the slot, is ``None``
    (the ``no_plan`` reason of the ``ev_q`` row).
    """
    items = plan.get(START_PLAN_KEY) if isinstance(plan, Mapping) else None
    if not isinstance(items, (list, tuple)):
        return None
    for item in items:
        if not isinstance(item, Mapping):
            continue
        stamp = _time(item.get("slot"))
        if stamp is None:
            continue
        moment = datetime.fromisoformat(stamp)
        if (moment.tzinfo is None) != (slot.tzinfo is None):
            continue
        if moment == slot:
            return _number(item.get("kwh"))
    return None


def start_plan_summary(plan: Any) -> dict[str, Any]:
    """``{"entries", "total_kwh"}`` of a plan dict's start plan; null when absent."""
    items = sanitize_start_plan(
        plan.get(START_PLAN_KEY) if isinstance(plan, Mapping) else None
    )
    if items is None:
        return {"entries": None, "total_kwh": None}
    return {
        "entries": len(items),
        "total_kwh": round(sum(i["kwh"] for i in items), 4),
    }


def sanitize_plan(raw: Any) -> dict[str, Any] | None:
    """A validated plan dict, or ``None`` when not a mapping or nothing usable."""
    if not isinstance(raw, Mapping):
        return None
    out: dict[str, Any] = {}
    for key in _NUMBERS:
        if (value := _number(raw.get(key))) is not None:
            out[key] = value
    for key in _TIMES:
        if (stamp := _time(raw.get(key))) is not None:
            out[key] = stamp
    for key in _TEXTS:
        value = raw.get(key)
        if isinstance(value, str) and value:
            out[key] = value
    start_plan = sanitize_start_plan(raw.get(START_PLAN_KEY))
    if start_plan is not None:
        out[START_PLAN_KEY] = start_plan
    return out or None


def session_actual_cost(
    session: Any, prices: Mapping[datetime, float] | None
) -> tuple[float | None, str | None]:
    """``(cost_eur, cost_basis)`` of the session; ``None`` when unpriced."""
    result = actual_session_charge_basis(session, None, HEALTH_OK, prices)
    return result[1], result[4]


def _dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


def _metric(
    planned: float | None,
    actual: float | None,
    unit: str,
    plan_reason: str | None,
    actual_reason: str = REASON_NO_ACTUAL,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "planned": planned,
        "actual": actual,
        "delta": None,
        "unit": unit,
    }
    if planned is None:
        out["reason"] = plan_reason or REASON_NO_PLAN
    elif actual is None:
        out["reason"] = actual_reason
    else:
        out["delta"] = actual - planned
    return out


def _time_metric(
    planned: Any, actual: datetime | None, plan_reason: str | None
) -> dict[str, Any]:
    p = _dt(planned)
    out: dict[str, Any] = {
        "planned": planned if p is not None else None,
        "actual": actual.isoformat() if actual is not None else None,
        "delta": None,
        "unit": "min",
    }
    if p is None:
        out["reason"] = plan_reason or REASON_NO_PLAN
    elif actual is None:
        out["reason"] = REASON_NO_ACTUAL
    else:
        try:
            out["delta"] = (actual - p).total_seconds() / 60.0
        except TypeError:  # naive against aware
            out["reason"] = REASON_NO_ACTUAL
    return out


def compare_session(
    session: Any,
    *,
    actual_cost_eur: float | None,
    cost_basis: str | None = None,
) -> dict[str, Any]:
    """Planned versus actual per metric: ``{planned, actual, delta, unit}``.

    ``delta`` is actual minus planned (minutes for times) and ``None`` with a
    ``reason`` whenever a side is unknown; it is never 0 for unknown.
    """
    plan = getattr(session, "plan", None)
    has_plan = isinstance(plan, Mapping) and bool(plan)
    plan = plan if has_plan else {}
    own = plan.get("unknown_reason") if has_plan else None

    def planned(key: str) -> tuple[float | None, str | None]:
        if not has_plan:
            return None, REASON_NO_PLAN
        return _number(plan.get(key)), own

    kwh = _number(getattr(session, "kwh", None))
    minutes = _number(getattr(session, "charging_min", None))
    max_kw = _number(getattr(session, "power_max_kw", None))
    if max_kw is None:
        max_kw = _number(getattr(session, "peak_kw", None))
    avg_kw = _number(getattr(session, "power_avg_kw", None))
    if avg_kw is None and kwh is not None and minutes:
        avg_kw = kwh / (minutes / 60.0)

    reason_for_time = own if has_plan else REASON_NO_PLAN
    soc_a = _number(getattr(session, "soc_plug_in", None))
    soc_b = _number(getattr(session, "soc_unplug", None))
    per_pct: float | None = None
    per_pct_reason = REASON_NO_ACTUAL
    if kwh is not None and soc_a is not None and soc_b is not None:
        if soc_b - soc_a >= MIN_SOC_GAIN_PCT:
            per_pct = kwh / (soc_b - soc_a)
        else:
            per_pct_reason = REASON_SOC_GAIN_TOO_SMALL

    def one(key: str, actual: float | None, unit: str) -> dict[str, Any]:
        p, reason = planned(key)
        return _metric(p, actual, unit, reason)

    out: dict[str, Any] = {
        "kwh": one("kwh", kwh, "kWh"),
        "avg_kw": one("avg_kw", avg_kw, "kW"),
        "max_kw": one("max_kw", max_kw, "kW"),
        "start": _time_metric(
            plan.get("start"), getattr(session, "start", None), reason_for_time
        ),
        "end": _time_metric(
            plan.get("end"), getattr(session, "run_end", None), reason_for_time
        ),
        "duration_min": one("duration_min", minutes, "min"),
        "cost_eur": one("cost_eur", _number(actual_cost_eur), "EUR"),
    }
    p, reason = planned("kwh_per_pct")
    metric = _metric(p, per_pct, "kWh/pct", reason, per_pct_reason)
    if metric["delta"] is not None and p:
        metric["delta_pct"] = metric["delta"] / p * 100.0
    out["kwh_per_pct"] = metric
    if cost_basis is not None:
        out["cost_eur"]["cost_basis"] = cost_basis
    if has_plan and plan.get("kwh_per_pct_source"):
        metric["planned_source"] = plan["kwh_per_pct_source"]
    return out
