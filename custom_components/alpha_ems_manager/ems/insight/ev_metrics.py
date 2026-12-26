"""Weekly EV charging metrics from the shadow plan (pure, insight only).

The shadow runner records one ``EvStep`` per planned quarter. ``required_kwh``
is compared with the planned grid-side energy; the charger ``efficiency`` is
not applied. The ring is in memory only, so a restart loses the week.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from ..assets.ev import EvCharger
from ..ev.const import HEALTH_OK, HEALTH_STALE
from ..ev.plan_view import expected_cost_eur

_QUARTER = timedelta(minutes=15)


@dataclass(frozen=True)
class EvStep:
    """One planned quarter; ``start`` is tz-aware and is the key."""

    start: datetime
    planned_kw: float
    price_eur_kwh: float
    pv_surplus_kw: float
    step_hours: float = 0.25

    def __post_init__(self) -> None:
        if self.start.tzinfo is None or self.start.utcoffset() is None:
            raise ValueError("EvStep.start must be timezone-aware")
        object.__setattr__(self, "start", self.start.astimezone(UTC))

    @property
    def kwh(self) -> float:
        return self.planned_kw * self.step_hours


@dataclass(frozen=True)
class EvWeek:
    delivered_kwh: float
    required_met: bool
    power_floor_ok: bool
    cheapest_kwh: float
    pv_kwh: float
    mean_price: float | None


def shadow_side_plan(charger: EvCharger, prices: Sequence[float]) -> tuple[float, ...]:
    """Grid-side kW per quarter of a side plan: cheapest quarters first.

    Pure and LP-neutral: it reads a copy of the prices and never touches the
    LP input. Quarters are sorted by (price, index) like ``weekly_ev_metrics``;
    unknown prices sort last. Full power per quarter, the last one trimmed (but
    not below the minimum power).
    """
    n = min(charger.steps, len(prices))
    plan = [0.0] * n
    step_h = charger.step_hours
    coeff = step_h * charger.efficiency
    left = charger.target_kwh
    if n <= 0 or left <= 1e-9 or coeff <= 0:
        return tuple(plan)

    def _key(i: int) -> tuple[bool, float, int]:
        p = prices[i]
        known = isinstance(p, int | float) and math.isfinite(p)
        return (not known, float(p) if known else 0.0, i)

    allowed = [i for i in range(n) if charger.spec.allowed[i]]
    for i in sorted(allowed, key=_key):
        if left <= 1e-9:
            break
        kw = min(charger.power_max_kw, left / coeff)
        kw = max(kw, min(charger.power_min_kw, charger.power_max_kw))
        plan[i] = kw
        left -= kw * coeff
    return tuple(plan)


#: Closed list of reasons a plan figure is not computable.
UNKNOWN_NO_PLAN = "no_plan"
UNKNOWN_NO_PRICE = "no_price"


def price_plan_kw(
    plan_kw: Sequence[float] | None,
    prices: Sequence[float | None] | None,
    step_hours: float,
) -> dict[str, float | int | str | None]:
    """Cost (EUR), grid kWh and charging quarters of a grid-side kW per quarter.

    Pure. Both plans of the shadow comparison go through this one function with
    the same ``prices`` and ``step_hours``, so their figures share a basis. The
    kW values are grid-side: the charger efficiency is already inside them.
    Anything not computable is ``None`` with ``unknown_reason`` from
    ``UNKNOWN_*`` (a planned quarter without a finite price is unknown, never 0).
    """
    unknown: dict[str, float | int | str | None] = {
        "cost_eur": None,
        "kwh": None,
        "quarters": None,
    }
    try:
        ok = (
            plan_kw is not None
            and prices is not None
            and math.isfinite(step_hours)
            and step_hours > 0
        )
        kw = [float(v) for v in plan_kw] if ok else []
        if not ok or not all(math.isfinite(v) for v in kw):
            return {**unknown, "unknown_reason": UNKNOWN_NO_PLAN}
    except (TypeError, ValueError):
        return {**unknown, "unknown_reason": UNKNOWN_NO_PLAN}
    cost = expected_cost_eur(kw, prices, step_hours)
    if cost is None:
        return {**unknown, "unknown_reason": UNKNOWN_NO_PRICE}
    return {
        "cost_eur": cost,
        "kwh": round(sum(v for v in kw if v > 0) * step_hours, 4),
        "quarters": sum(1 for v in kw if v > 0),
        "unknown_reason": None,
    }


def departure_at(charger: EvCharger, plan_start: datetime) -> datetime:
    """Absolute departure; ``departure_step`` is relative to the plan start."""
    return plan_start + charger.departure_step * _QUARTER


def merge_steps(existing: Iterable[EvStep], new: Sequence[EvStep]) -> list[EvStep]:
    """Keep older steps, replace everything from the new plan's first quarter."""
    if not new:
        return list(existing)
    first = new[0].start
    return [s for s in existing if s.start < first] + list(new)


def weekly_ev_metrics(
    steps: Sequence[EvStep], charger: EvCharger, plan_start: datetime
) -> EvWeek:
    """Session metrics over the window ``plan_start <= start < departure``."""
    end = departure_at(charger, plan_start)
    window = [s for s in steps if plan_start <= s.start < end]
    delivered = sum(s.kwh for s in window)
    floor_ok = not charger.violates_minimum([s.planned_kw for s in window])

    cheapest = 0.0
    per_quarter = charger.power_max_kw * charger.step_hours
    if window and per_quarter > 0 and charger.required_kwh > 0:
        n = math.ceil(charger.required_kwh / per_quarter - 1e-9)
        order = sorted(
            range(len(window)), key=lambda i: (window[i].price_eur_kwh, window[i].start)
        )
        cheapest = sum(window[i].kwh for i in order[:n])

    pv = sum(min(s.planned_kw, s.pv_surplus_kw) * s.step_hours for s in steps)
    total = sum(s.kwh for s in steps)
    mean = sum(s.price_eur_kwh * s.kwh for s in steps) / total if total > 0 else None
    return EvWeek(
        delivered_kwh=delivered,
        required_met=delivered >= charger.required_kwh - 1e-9,
        power_floor_ok=floor_ok,
        cheapest_kwh=cheapest,
        pv_kwh=pv,
        mean_price=mean,
    )


ACTUAL_NO_ENERGY_COUNTER = "no_energy_counter"
ACTUAL_POWER_STALE = "power_sensor_stale"
ACTUAL_NO_SESSION = "no_session"
ACTUAL_JOINT_NOT_RUN = "joint_not_run"
ACTUAL_NO_EV_SPEC = "no_ev_spec"
ACTUAL_RECOGNITION_NOT_OK = "recognition_not_ok"
ACTUAL_REASONS = frozenset(
    {
        ACTUAL_NO_EV_SPEC,
        ACTUAL_RECOGNITION_NOT_OK,
        ACTUAL_NO_ENERGY_COUNTER,
        ACTUAL_POWER_STALE,
        ACTUAL_NO_SESSION,
        ACTUAL_JOINT_NOT_RUN,
    }
)


def _finite(value: object) -> float | None:
    ok = isinstance(value, int | float) and not isinstance(value, bool)
    return float(value) if ok and math.isfinite(value) else None  # type: ignore[arg-type]


COST_BASIS_WEIGHTED = "weighted"
COST_BASIS_AVERAGE = "average_fallback"
COST_BASES = frozenset({COST_BASIS_WEIGHTED, COST_BASIS_AVERAGE})


def actual_session_charge(
    session: object | None,
    counter_kwh: float | None,
    power_health: str | None,
    prices_by_start: Mapping[datetime, float] | None,
) -> tuple[float | None, float | None, int | None, str | None]:
    """``(kwh, cost_eur, quarters, reason)``; no ``cost_basis`` marker."""
    return actual_session_charge_basis(
        session, counter_kwh, power_health, prices_by_start
    )[:4]


def actual_session_charge_basis(
    session: object | None,
    counter_kwh: float | None,
    power_health: str | None,
    prices_by_start: Mapping[datetime, float] | None,
) -> tuple[float | None, float | None, int | None, str | None, str | None]:
    """``(kwh, cost_eur, quarters, reason, cost_basis)`` of the current/last session.

    Pure and read-only. ``session`` is a recorded ``ChargeSession`` (``kwh`` is
    integrated from the power sensor). ``counter_kwh`` is the fresh reading of
    the energy-added role, ``None`` when the role is unset or unreadable;
    ``power_health`` is the ``ems.ev.health`` value of the power sensor. kWh
    comes from the counter first, then from fresh power. Without kWh the reason
    is ``power_sensor_stale`` (power stale) or ``no_energy_counter``, and
    ``no_session`` without a session; the staleness rule itself is not changed.
    ``cost_eur`` weights each quarter's market price by the kWh charged in it
    (``cost_basis`` ``weighted``); a counter total scales those weights. Without
    stored per-quarter energy it is the kWh times the mean quarter price
    (``average_fallback``). It stays ``None`` when a quarter has no price (never
    a guess); ``cost_basis`` is then ``None`` too.
    """
    if session is None:
        return None, None, None, ACTUAL_NO_SESSION, None
    start = getattr(session, "start", None)
    end = getattr(session, "run_end", None)
    minutes = _finite(getattr(session, "charging_min", None))
    if minutes is None and isinstance(start, datetime) and isinstance(end, datetime):
        minutes = (end - start).total_seconds() / 60.0
    quarters = max(1, math.ceil(minutes / 15.0 - 1e-9)) if minutes else None
    kwh = _finite(counter_kwh)
    if kwh is None and power_health == HEALTH_OK:
        kwh = _finite(getattr(session, "kwh", None))
    if kwh is None or kwh < 0:
        reason = ACTUAL_POWER_STALE if power_health == HEALTH_STALE else None
        return None, None, None, reason or ACTUAL_NO_ENERGY_COUNTER, None
    cost = None
    basis = None
    weights = _weights(getattr(session, "quarter_kwh", None))
    if weights and prices_by_start and isinstance(start, datetime):
        found = [
            _finite(prices_by_start.get(start + _QUARTER * i))
            for i in range(len(weights))
        ]
        total = sum(weights)
        if all(p is not None for p in found) and total > 0:
            scale = kwh / total if counter_kwh is not None else 1.0
            cost = round(
                scale * sum(w * p for w, p in zip(weights, found, strict=True)), 4
            )  # type: ignore[operator]
            basis = COST_BASIS_WEIGHTED
    elif quarters and prices_by_start and isinstance(start, datetime):
        found = [
            _finite(prices_by_start.get(start + _QUARTER * i)) for i in range(quarters)
        ]
        if all(p is not None for p in found):
            cost = round(kwh * sum(found) / quarters, 4)  # type: ignore[arg-type]
            basis = COST_BASIS_AVERAGE
    return round(kwh, 4), cost, quarters, None, basis


def _weights(raw: object) -> tuple[float, ...] | None:
    if not isinstance(raw, (list, tuple)) or not raw:
        return None
    out = [_finite(v) for v in raw]
    return None if any(v is None or v < 0 for v in out) else tuple(out)  # type: ignore[arg-type,operator]


def newest_session_power_profile(
    sessions: Iterable[object] | None,
) -> dict[str, float | None]:
    """Power profile of the newest recorded session; every figure ``None`` if none.

    Pure and read-only. Keys: ``power_avg_kw``, ``power_p10_kw``,
    ``power_max_kw`` and ``minutes_to_90pct``.
    """
    keys = ("power_avg_kw", "power_p10_kw", "power_max_kw", "minutes_to_90pct")
    dated = [
        s for s in sessions or [] if isinstance(getattr(s, "start", None), datetime)
    ]
    newest = max(dated, key=lambda s: s.start, default=None)
    return {k: _finite(getattr(newest, k, None)) for k in keys}


def ev_session_shadow_row(
    session: object, actual_cost_eur: float | None, cost_basis: str | None = None
) -> dict[str, object] | None:
    """Shadow-log row (component ``ev``) of one closed session; pure.

    One row per session (the plan snapshot holds totals only), keyed by the
    quarter of the session start. ``wk`` is the planned kWh, ``ak`` the session
    kWh, the price is cost / kWh; an unknown side stays ``None`` with the reason
    ``no_plan`` / ``no_actual`` (never 0). ``None`` without a tz-aware start.
    """
    from ..ev.plan_compare import REASON_NO_ACTUAL, compare_session
    from .shadow_log import COMPONENT_EV, build_row

    start = getattr(session, "start", None)
    if not isinstance(start, datetime) or start.tzinfo is None:
        return None
    slot = start.replace(
        minute=start.minute - start.minute % 15, second=0, microsecond=0
    )
    cmp = compare_session(
        session, actual_cost_eur=actual_cost_eur, cost_basis=cost_basis
    )
    planned = cmp["kwh"]["planned"]
    actual = cmp["kwh"]["actual"]
    cost = _finite(actual_cost_eur)
    price = cost / actual if cost is not None and actual else None
    reasons = {"wk": cmp["kwh"].get("reason") or "no_plan", "ak": REASON_NO_ACTUAL}
    return build_row(slot, COMPONENT_EV, planned, actual, price, reasons=reasons)


def ev_quarter_shadow_row(
    slot: datetime,
    planned_kwh: float | None,
    actual_kwh: float | None,
    price: float | None,
    reasons: dict[str, str] | None = None,
) -> dict[str, object]:
    """Shadow-log row (component ``ev_q``) of one quarter of a charge run; pure.

    Keyed by the quarter start ``slot``. An unknown side stays ``None`` with the
    reason ``no_plan`` / ``no_actual`` (never 0); ``reasons`` may override them.
    """
    from ..ev.plan_compare import REASON_NO_ACTUAL
    from .shadow_log import COMPONENT_EV_QUARTER, build_row

    merged = {"wk": "no_plan", "ak": REASON_NO_ACTUAL, **(reasons or {})}
    return build_row(
        slot,
        COMPONENT_EV_QUARTER,
        planned_kwh,
        actual_kwh,
        price,
        reasons=merged,
    )
