"""Learn the boiler's heat-pump and element power levels from quarter energy.

Pure functions, no Home Assistant imports. Input is the measured boiler energy
per full quarter (kWh) with legionella-window quarters already left out; a
quarter whose energy is ``None`` (partial or missing) is ignored.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

#: Quarter-hour length in hours: kW = kWh / QUARTER_H.
QUARTER_H = 0.25
#: A quarter average at or below this (kW) is standby, not heating.
STANDBY_KW = 0.05
#: Active quarter averages up to this (kW) are heat-pump quarters; above it element.
SPLIT_KW = 1.2
#: Minimum quarters before a level is reported.
MIN_HEAT_PUMP_QUARTERS = 8
MIN_ELEMENT_QUARTERS = 3
#: Percentile of the element quarters used as element level (a lower bound,
#: because a quarter average smooths the peak).
ELEMENT_PERCENTILE = 0.9


@dataclass(frozen=True)
class BoilerPowerLevels:
    """Learned levels in kW (``None`` below the minimum count) and counts."""

    heat_pump_kw: float | None
    element_kw: float | None
    heat_pump_quarters: int
    element_quarters: int


def _median(values: list[float]) -> float:
    s = sorted(values)
    mid = len(s) // 2
    return s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2


def _percentile(values: list[float], q: float) -> float:
    s = sorted(values)
    return s[min(len(s) - 1, math.ceil(q * len(s)) - 1)]


def learn_boiler_power_levels(quarters: Iterable[float | None]) -> BoilerPowerLevels:
    """Heat-pump level (median) and element level (high percentile) in kW."""
    kws = [
        q / QUARTER_H for q in quarters if q is not None and math.isfinite(q) and q >= 0
    ]
    active = [k for k in kws if k > STANDBY_KW]
    hp = [k for k in active if k <= SPLIT_KW]
    el = [k for k in active if k > SPLIT_KW]
    return BoilerPowerLevels(
        heat_pump_kw=(
            round(_median(hp), 4) if len(hp) >= MIN_HEAT_PUMP_QUARTERS else None
        ),
        element_kw=(
            round(_percentile(el, ELEMENT_PERCENTILE), 4)
            if len(el) >= MIN_ELEMENT_QUARTERS
            else None
        ),
        heat_pump_quarters=len(hp),
        element_quarters=len(el),
    )


def _valid_kws(quarters: Iterable[float | None]) -> list[float]:
    return [
        q / QUARTER_H for q in quarters if q is not None and math.isfinite(q) and q >= 0
    ]


def count_quarters(quarters: Iterable[float | None]) -> tuple[int, int]:
    """``(quarters seen, quarters above SPLIT_KW)``; partial or invalid ones skipped."""
    kws = _valid_kws(quarters)
    return len(kws), sum(1 for k in kws if k > SPLIT_KW)


def element_peak_kw(quarters: Iterable[float | None]) -> float | None:
    """Highest quarter average (kW) above ``SPLIT_KW``, or ``None``.

    Needs at least ``MIN_ELEMENT_QUARTERS`` such quarters (the rule of the
    element level), so one noisy quarter does not set a peak. Meant for the
    unmasked quarters (legionella windows included), where the element is the
    only thing that runs. A quarter average smooths the true peak, so this is
    a lower bound of the element power.
    """
    el = [k for k in _valid_kws(quarters) if k > SPLIT_KW]
    return round(max(el), 4) if len(el) >= MIN_ELEMENT_QUARTERS else None
