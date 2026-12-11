"""Pure weekly reconciliation rollup, wear check and diagnostics serialiser.

``check_wear`` compares the wear cost implied by the planned discharge with the
one implied by the measured discharge, per day. The unit is the LP's: EUR per DC
kWh discharged, so the AC discharge is divided by ``eta_discharge``.

``summarise_week`` rolls day-level money, wear and balance results into one
status. Empty input is ``"no_data"``, never ok.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, tzinfo
from typing import Any

from .ledger import LedgerSample
from .reconcile_money import MONEY_ABS_TOL_EUR, MONEY_REL_TOL, MoneyReport

WEAR_ABS_TOL_EUR = 0.005
WEAR_REL_TOL = 0.005

STATUS_OK = "ok"
STATUS_FAILING = "failing"
STATUS_NO_DATA = "no_data"

__all__ = [
    "MONEY_ABS_TOL_EUR",
    "MONEY_REL_TOL",
    "WEAR_ABS_TOL_EUR",
    "WEAR_REL_TOL",
    "WearReport",
    "WeekReconciliation",
    "check_wear",
    "reconciliation_as_dict",
    "summarise_week",
]

_DECIMALS = 6


@dataclass(frozen=True)
class WearReport:
    """Ledger versus measured wear cost of one day (EUR)."""

    day: date
    ledger_wear_eur: float
    measured_wear_eur: float
    ok: bool


@dataclass(frozen=True)
class WeekReconciliation:
    """Rollup of the day-level checks of one week."""

    status: str
    failing_days: tuple[date, ...]
    days: int


def check_wear(
    samples: Sequence[LedgerSample],
    *,
    wear_eur_per_dc_kwh: float,
    eta_discharge: float,
    tz: tzinfo = UTC,
) -> list[WearReport]:
    """Return one ``WearReport`` per day with measured discharge, sorted by day.

    A sample without ``measured_discharge_kwh`` is skipped on both sides; a day
    with no such sample gets no report.
    """
    ledger: dict[date, float] = defaultdict(float)
    measured: dict[date, float] = defaultdict(float)
    for s in samples:
        if s.measured_discharge_kwh is None:
            continue
        day = s.slot_start.astimezone(tz).date()
        ledger[day] += wear_eur_per_dc_kwh * s.discharge_kwh / eta_discharge
        measured[day] += wear_eur_per_dc_kwh * s.measured_discharge_kwh / eta_discharge
    reports = []
    for day in sorted(ledger):
        led, mea = ledger[day], measured[day]
        tol = max(WEAR_ABS_TOL_EUR, WEAR_REL_TOL * abs(led))
        reports.append(
            WearReport(
                day=day,
                ledger_wear_eur=round(led, _DECIMALS),
                measured_wear_eur=round(mea, _DECIMALS),
                ok=abs(mea - led) <= tol,
            )
        )
    return reports


def summarise_week(
    money: Sequence[MoneyReport],
    wear: Sequence[WearReport],
    balance_ok_by_day: Mapping[date, bool] | None = None,
) -> WeekReconciliation:
    """Roll the day results up; any failing day fails the week."""
    balance = balance_ok_by_day or {}
    all_days = {r.day for r in money} | {r.day for r in wear} | set(balance)
    if not all_days:
        return WeekReconciliation(STATUS_NO_DATA, (), 0)
    bad = {r.day for r in money if not r.ok}
    bad |= {r.day for r in wear if not r.ok}
    bad |= {d for d, ok in balance.items() if not ok}
    return WeekReconciliation(
        status=STATUS_FAILING if bad else STATUS_OK,
        failing_days=tuple(sorted(bad)),
        days=len(all_days),
    )


def reconciliation_as_dict(week: Any) -> dict[str, Any] | None:
    """Return the JSON diagnostics form of a week result, ``None`` if absent."""
    if not isinstance(week, WeekReconciliation):
        return None
    return {
        "reconciliation_ok": week.status == STATUS_OK,
        "status": week.status,
        "failing_days": [d.isoformat() for d in week.failing_days],
        "days": week.days,
    }
