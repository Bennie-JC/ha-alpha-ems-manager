"""Per-quarter energy-balance reconciliation with a daily summary (pure Python).

Post-hoc kWh check of settled quarters: does measured energy close?  This is
not the W-based runtime check of ``energy_balance.py`` and shares no code with it.

Convention: every flow is a non-negative kWh magnitude in the named direction.
residual = import + pv + discharge - export - charge - load - ev - boiler - airco
(positive: more energy in than accounted for).
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from itertools import pairwise

QUARTER_MINUTES = 15
ABSOLUTE_TOLERANCE_KWH = 0.02
RELATIVE_TOLERANCE = 0.03
DAY_DEVIATION_LIMIT = 0.01
_SLACK = 1e-12

STATUS_OK = "ok"
STATUS_DEVIATION = "deviation"
STATUS_UNKNOWN = "unknown"


@dataclass(frozen=True)
class QuarterFlows:
    """Measured energy of one quarter in kWh; None means not measured."""

    start: datetime
    grid_import_kwh: float | None
    grid_export_kwh: float | None
    pv_kwh: float | None
    battery_discharge_kwh: float | None
    battery_charge_kwh: float | None
    load_kwh: float | None
    ev_kwh: float | None
    boiler_kwh: float | None
    airco_kwh: float | None


@dataclass(frozen=True)
class DayReport:
    """Reconciliation summary of one local day."""

    date: date
    status: str
    quarters_expected: int
    quarters_seen: int
    quarters_known: int
    quarters_unknown: int
    quarters_missing: int
    flagged_quarters: tuple[datetime, ...]
    signed_residual_kwh: float
    deviation_fraction: float


@dataclass(frozen=True)
class BalanceReport:
    """Daily reports sorted by date."""

    days: tuple[DayReport, ...]


def _values(q: QuarterFlows) -> tuple[float | None, ...]:
    return (
        q.grid_import_kwh,
        q.grid_export_kwh,
        q.pv_kwh,
        q.battery_discharge_kwh,
        q.battery_charge_kwh,
        q.load_kwh,
        q.ev_kwh,
        q.boiler_kwh,
        q.airco_kwh,
    )


def _is_known(q: QuarterFlows) -> bool:
    return all(v is not None and math.isfinite(v) and v >= 0.0 for v in _values(q))


def _residual(q: QuarterFlows) -> float:
    return (
        q.grid_import_kwh
        + q.pv_kwh
        + q.battery_discharge_kwh
        - q.grid_export_kwh
        - q.battery_charge_kwh
        - q.load_kwh
        - q.ev_kwh
        - q.boiler_kwh
        - q.airco_kwh
    )


def _supply(q: QuarterFlows) -> float:
    return q.grid_import_kwh + q.pv_kwh + q.battery_discharge_kwh


def _tolerance(q: QuarterFlows) -> float:
    return max(ABSOLUTE_TOLERANCE_KWH, RELATIVE_TOLERANCE * max(_values(q)))


def expected_quarters(day: date, tz: tzinfo) -> int:
    """Number of 15-minute slots between two local midnights (92/96/100)."""
    start = datetime.combine(day, time(), tzinfo=tz)
    end = datetime.combine(day + timedelta(days=1), time(), tzinfo=tz)
    # Aware subtraction with a shared tzinfo is wall-clock; compare in UTC.
    seconds = (end.astimezone(UTC) - start.astimezone(UTC)).total_seconds()
    return round(seconds / 60) // QUARTER_MINUTES


def reconcile_balance(quarters: Iterable[QuarterFlows], tz: tzinfo) -> BalanceReport:
    """Check each quarter closes and summarise per local day."""
    items = sorted(quarters, key=lambda q: q.start)
    for a, b in pairwise(items):
        if a.start == b.start:
            raise ValueError(f"duplicate quarter start {a.start.isoformat()}")
    by_day: dict[date, list[QuarterFlows]] = defaultdict(list)
    for q in items:
        by_day[q.start.astimezone(tz).date()].append(q)

    days: list[DayReport] = []
    for day in sorted(by_day):
        qs = by_day[day]
        known = [q for q in qs if _is_known(q)]
        flagged = tuple(q.start for q in known if abs(_residual(q)) > _tolerance(q))
        signed = sum(_residual(q) for q in known)
        supply = sum(_supply(q) for q in known)
        deviation = (
            sum(abs(_residual(q)) for q in known) / supply if supply > 0 else 0.0
        )
        if not known:
            status = STATUS_UNKNOWN
        elif deviation <= DAY_DEVIATION_LIMIT + _SLACK:
            status = STATUS_OK
        else:
            status = STATUS_DEVIATION
        expected = expected_quarters(day, tz)
        days.append(
            DayReport(
                date=day,
                status=status,
                quarters_expected=expected,
                quarters_seen=len(qs),
                quarters_known=len(known),
                quarters_unknown=len(qs) - len(known),
                quarters_missing=max(0, expected - len(qs)),
                flagged_quarters=flagged,
                signed_residual_kwh=signed,
                deviation_fraction=deviation,
            )
        )
    return BalanceReport(days=tuple(days))
