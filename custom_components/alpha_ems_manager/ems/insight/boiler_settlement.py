"""Planned against measured boiler energy and cost per quarter and per day.

Pure, no HA imports. The *planned* series is the frozen shadow plan of the day
(``DayRecord.boiler_planned_kwh``), the *measured* series the boiler role
quarters. Both are priced at the same quarter's all-in import price from the
integration's own price store. The reference is the measured cost of the
running automation, labelled ``reference_measured``: it is a comparison, never
a saving claim.

Only quarters with a planned value, a measured value and a price count. Below
``BOILER_MIN_COVERAGE`` of the day's quarters every field is ``None`` (never 0).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from .boiler_cost import BOILER_MIN_COVERAGE

REFERENCE_LABEL = "reference_measured"

#: Summary keys, in the order they are stored on the finance day row.
SUMMARY_FIELDS = (
    "planned_kwh",
    "planned_eur",
    "measured_kwh",
    "measured_eur",
    "delta_kwh",
    "delta_eur",
    "overlap_kwh",
    "coverage",
)


@dataclass(frozen=True)
class BoilerQuarterSettlement:
    """One quarter; every value ``None`` when the quarter is not covered."""

    index: int
    planned_kwh: float | None
    measured_kwh: float | None
    price_eur_kwh: float | None
    planned_eur: float | None
    measured_eur: float | None
    delta_eur: float | None


@dataclass(frozen=True)
class BoilerDaySettlement:
    """Per-quarter rows and the day summary (``measured`` minus ``planned``)."""

    rows: tuple[BoilerQuarterSettlement, ...]
    planned_kwh: float | None
    planned_eur: float | None
    measured_kwh: float | None
    measured_eur: float | None
    delta_kwh: float | None
    delta_eur: float | None
    overlap_kwh: float | None
    coverage: float | None
    reference: str = REFERENCE_LABEL

    def summary(self) -> dict[str, float | str | None]:
        """The day summary as a flat dict (what the finance row stores)."""
        out: dict[str, float | str | None] = {
            name: getattr(self, name) for name in SUMMARY_FIELDS
        }
        out["reference"] = self.reference
        return out


def _ok(value: float | None) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _at(series: Sequence[float | None] | None, i: int) -> float | None:
    if series is None or i >= len(series):
        return None
    value = series[i]
    return value if _ok(value) else None


def settle_boiler_day(
    planned_kwh: Sequence[float | None] | None,
    measured_kwh: Sequence[float | None] | None,
    buy_prices: Sequence[float | None] | None,
    quarters: int,
) -> BoilerDaySettlement:
    """Settle one day; ``quarters`` is 92, 96 or 100 on a DST day."""
    count = max(int(quarters), 0)
    empty_rows = tuple(
        BoilerQuarterSettlement(i, None, None, None, None, None, None)
        for i in range(count)
    )
    none = BoilerDaySettlement(
        empty_rows, None, None, None, None, None, None, None, None
    )
    if count <= 0 or not planned_kwh or not measured_kwh or not buy_prices:
        return none
    rows: list[BoilerQuarterSettlement] = []
    covered = 0
    plan_kwh = plan_eur = meas_kwh = meas_eur = overlap = 0.0
    for i in range(count):
        plan, meas, price = (
            _at(planned_kwh, i),
            _at(measured_kwh, i),
            _at(buy_prices, i),
        )
        if plan is None or meas is None or price is None:
            rows.append(BoilerQuarterSettlement(i, None, None, None, None, None, None))
            continue
        covered += 1
        plan_eur_q, meas_eur_q = plan * price, meas * price
        plan_kwh += plan
        meas_kwh += meas
        plan_eur += plan_eur_q
        meas_eur += meas_eur_q
        overlap += min(plan, meas)
        rows.append(
            BoilerQuarterSettlement(
                i, plan, meas, price, plan_eur_q, meas_eur_q, meas_eur_q - plan_eur_q
            )
        )
    if covered < BOILER_MIN_COVERAGE * count:
        return none
    return BoilerDaySettlement(
        tuple(rows),
        plan_kwh,
        plan_eur,
        meas_kwh,
        meas_eur,
        meas_kwh - plan_kwh,
        meas_eur - plan_eur,
        overlap,
        covered / count,
    )
