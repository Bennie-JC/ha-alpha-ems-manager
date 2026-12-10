"""Weekly EV charging metrics from the shadow plan (pure, insight only).

The shadow runner records one ``EvStep`` per planned quarter. ``required_kwh``
is compared with the planned grid-side energy; the charger ``efficiency`` is
not applied. The ring is in memory only, so a restart loses the week.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from ..assets.ev import EvCharger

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
