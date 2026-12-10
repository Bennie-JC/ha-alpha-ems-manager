"""Pure money reconciliation: measured flows against the ledger, per day.

Recomputes the money the ledger claims from the measured fields of
``LedgerSample`` and compares it with the ledger ``net_eur`` per day. Gain is
positive, like the ledger. The ledger ``net_eur`` includes wear, so the measured
side subtracts the same wear term computed from the measured discharge.

``net_eur`` also includes a SoC term the meters cannot see. Pass it per slot as
``soc_adjustment_eur`` to remove it from the ledger side; without it the
comparison is exact for the ``baseline`` source only.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, tzinfo

from .ledger import LedgerSample

MONEY_ABS_TOL_EUR = 0.005
MONEY_REL_TOL = 0.005

_DECIMALS = 6


@dataclass(frozen=True)
class SlotPrice:
    """Import and export price of one slot (EUR/kWh)."""

    import_eur_kwh: float
    export_eur_kwh: float


@dataclass(frozen=True)
class MoneyReport:
    """Measured versus ledger money of one day."""

    day: date
    measured_eur: float
    ledger_eur: float
    delta: float
    ok: bool
    usable: int
    unmeasured: int
    unpriced: int


@dataclass
class _Day:
    measured: float = 0.0
    ledger: float = 0.0
    usable: int = 0
    unmeasured: int = 0
    unpriced: int = 0


def money_from_measurements(
    samples: Sequence[LedgerSample],
    prices: Mapping[datetime, SlotPrice],
    *,
    wear_eur_per_dc_kwh: float = 0.0,
    eta_discharge: float = 1.0,
    soc_adjustment_eur: Mapping[datetime, float] | None = None,
    tz: tzinfo = UTC,
) -> list[MoneyReport]:
    """Return one ``MoneyReport`` per day, sorted by day."""
    if len({s.source for s in samples}) > 1:
        raise ValueError("samples must all come from one plan source")
    need_discharge = wear_eur_per_dc_kwh > 0
    days: dict[date, _Day] = defaultdict(_Day)
    for s in samples:
        acc = days[s.slot_start.astimezone(tz).date()]
        price = prices.get(s.slot_start)
        if price is None:
            acc.unpriced += 1
            continue
        if (
            s.measured_import_kwh is None
            or s.measured_export_kwh is None
            or (need_discharge and s.measured_discharge_kwh is None)
        ):
            acc.unmeasured += 1
            continue
        money = (
            s.measured_export_kwh * price.export_eur_kwh
            - s.measured_import_kwh * price.import_eur_kwh
        )
        if need_discharge:
            money -= wear_eur_per_dc_kwh * (s.measured_discharge_kwh / eta_discharge)
        acc.measured += money
        acc.ledger += s.net_eur - (soc_adjustment_eur or {}).get(s.slot_start, 0.0)
        acc.usable += 1
    reports = []
    for day in sorted(days):
        acc = days[day]
        delta = acc.measured - acc.ledger
        tol = max(MONEY_ABS_TOL_EUR, MONEY_REL_TOL * abs(acc.ledger))
        reports.append(
            MoneyReport(
                day=day,
                measured_eur=round(acc.measured, _DECIMALS),
                ledger_eur=round(acc.ledger, _DECIMALS),
                delta=round(delta, _DECIMALS),
                ok=acc.usable > 0 and abs(delta) <= tol,
                usable=acc.usable,
                unmeasured=acc.unmeasured,
                unpriced=acc.unpriced,
            )
        )
    return reports
