"""Per-day split of battery charge into grid and PV energy, with coverage.

Pure module, no Home Assistant imports, no I/O. It reads one entry of
``battery_flow_register.days`` (``date``, ``grid_charge_kwh``, ``pv_charge_kwh``,
``quarters_recorded``, ``quarters_expected``, ``coverage_ratio``; any value may
be None) and reports the day totals.

Quarters with unknown figures are already left out of the entry's sums and only
lower the coverage; they are never counted as 0. A day without a known quarter
reports None totals, not 0.

Basis: the values are the register's AC-side figures (grid share is
``min(imported, drawn)``). They are not verified against the inverter's
roughly DC-basis counter, so the result is labelled ``estimated``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

LABEL = "estimated"


def _num(value: Any) -> float | None:
    """Finite non-negative number, else None (bool and text are unknown)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    v = float(value)
    if not math.isfinite(v) or v < 0:
        return None
    return v


def _count(value: Any) -> int | None:
    n = _num(value)
    return None if n is None else int(n)


def split_day(entry: Mapping) -> dict:
    """Return grid/PV charge totals and coverage for one register day entry."""
    recorded = _count(entry.get("quarters_recorded"))
    expected = _count(entry.get("quarters_expected"))
    grid = _num(entry.get("grid_charge_kwh"))
    pv = _num(entry.get("pv_charge_kwh"))

    coverage: float | None = None
    if recorded is not None and expected:
        coverage = min(1.0, recorded / expected)
    else:
        given = _num(entry.get("coverage_ratio"))
        if given is not None:
            coverage = min(1.0, given)

    if recorded == 0:
        grid = pv = None

    return {
        "grid_kwh": grid,
        "pv_kwh": pv,
        "quarters_recorded": recorded,
        "quarters_expected": expected,
        "coverage_ratio": coverage,
        "label": LABEL,
    }
