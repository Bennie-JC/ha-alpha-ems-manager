"""Measured grid export that a connected car or a short-supplied boiler could have used.

Pure, no HA imports. Information only: it feeds no sum, plan or actuator.

Per quarter (0.25 h) the boiler goes first: ``boiler_room`` is the planned but
not delivered energy, capped at what the boiler can draw in a quarter (a lower
bound of what it could take). The rest of the export goes to a connected car,
only when it is at least the charger's minimum power, up to the car's cap for
the quarter minus what it already charged. The value of one absorbed kWh is
the import avoided minus the export price lost (``buy - sell``).

Only quarters with a measured export and both prices count. Below
``BOILER_MIN_COVERAGE`` of the day's quarters every field is ``None`` (never 0).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from ..planner.ev_inputs import charger_power_kw
from .boiler_cost import BOILER_MIN_COVERAGE

QUARTER_H = 0.25

#: Summary keys, in the order they are stored on the finance day row.
SUMMARY_FIELDS = ("missed_kwh", "missed_eur", "boiler_kwh", "car_kwh", "coverage")


@dataclass(frozen=True)
class SurplusExportMissed:
    """Day totals; every value ``None`` when the day is not covered."""

    missed_kwh: float | None
    missed_eur: float | None
    boiler_kwh: float | None
    car_kwh: float | None
    coverage: float | None

    def summary(self) -> dict[str, float | None]:
        """The day summary as a flat dict (what the finance row stores)."""
        return {name: getattr(self, name) for name in SUMMARY_FIELDS}


def _num(series: Sequence[float | None] | None, i: int) -> float | None:
    if series is None or i >= len(series):
        return None
    value = series[i]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def settle_surplus_export(
    export_kwh: Sequence[float | None] | None,
    boiler_planned_kwh: Sequence[float | None] | None,
    boiler_measured_kwh: Sequence[float | None] | None,
    ev_measured_kwh: Sequence[float | None] | None,
    ev_connected: Sequence[bool | None] | None,
    buy_prices: Sequence[float | None] | None,
    sell_prices: Sequence[float | None] | None,
    quarters: int,
    *,
    boiler_max_kw: float,
    ev_min_current_a: float,
    ev_phases: int,
    ev_max_kw: float | None = None,
) -> SurplusExportMissed:
    """Settle one finished day; ``quarters`` is 92, 96 or 100 on a DST day."""
    count = max(int(quarters), 0)
    none = SurplusExportMissed(None, None, None, None, None)
    if count <= 0 or not export_kwh or not buy_prices or not sell_prices:
        return none
    boiler_cap = max(_finite(boiler_max_kw), 0.0) * QUARTER_H
    min_kw = charger_power_kw(_finite(ev_min_current_a), int(ev_phases))
    car_cap = max(ev_max_kw if _finite(ev_max_kw, None) is not None else 0.0, min_kw)
    car_cap_kwh = car_cap * QUARTER_H
    covered = 0
    boiler_total = car_total = eur = 0.0
    for i in range(count):
        export = _num(export_kwh, i)
        buy, sell = _num(buy_prices, i), _num(sell_prices, i)
        if export is None or buy is None or sell is None:
            continue
        covered += 1
        export = max(export, 0.0)
        planned, measured = _num(boiler_planned_kwh, i), _num(boiler_measured_kwh, i)
        room = 0.0
        if planned is not None and measured is not None:
            room = min(max(0.0, planned - measured), boiler_cap)
        boiler_part = min(export, room)
        rest = export - boiler_part
        car_part = 0.0
        ev = _num(ev_measured_kwh, i)
        connected = ev_connected[i] if ev_connected and i < len(ev_connected) else None
        if connected is True and ev is not None and rest / QUARTER_H >= min_kw:
            car_part = max(0.0, min(rest, car_cap_kwh - ev))
        boiler_total += boiler_part
        car_total += car_part
        eur += (boiler_part + car_part) * (buy - sell)
    coverage = covered / count
    if coverage < BOILER_MIN_COVERAGE:
        return none
    return SurplusExportMissed(
        boiler_total + car_total, eur, boiler_total, car_total, coverage
    )


def _finite(value: object, default: float | None = 0.0) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return float(value) if math.isfinite(value) else default
