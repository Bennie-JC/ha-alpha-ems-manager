"""Per-quarter meter-basis difference: P1 net import minus inverter grid net import.

Pure arithmetic over closed quarter integrals. Measurement only: nothing here
feeds control, the reserve, the floor or any learner.
"""

from __future__ import annotations

import math
from typing import Any

from ...quarter import MIN_QUARTER_COVERAGE

REASON_NO_ALT_SOURCE = "no_alt_source"
REASON_LOW_COVERAGE = "low_coverage"
REASON_NO_COUNTER = "no_counter"
REASON_COUNTER_RESET = "counter_reset"
#: Source of the sealed day row's ``meter_basis_diff_kwh``.
METER_BASIS_SOURCE_QUARTERS = "quarters"
METER_BASIS_SOURCE_COUNTERS = "counters"


def _usable(result: Any) -> bool:
    return (
        result is not None
        and result.coverage >= MIN_QUARTER_COVERAGE
        and result.energy_kwh is not None
    )


def meter_basis_diff(
    p1_import: Any, p1_export: Any, alt_import: Any, alt_export: Any
) -> tuple[float | None, str | None]:
    """Return ``(kwh, reason)``; positive means P1 reads more net import.

    Each argument is a closed quarter result (``energy_kwh`` and ``coverage``)
    or None. The value is None with a reason when any of the four is missing or
    below ``MIN_QUARTER_COVERAGE``; it is never a made-up zero. The sign is kept
    (a net-export quarter gives the signed difference, no clamp).
    """
    parts = (p1_import, p1_export, alt_import, alt_export)
    if not all(_usable(part) for part in parts):
        return None, REASON_LOW_COVERAGE
    kwh = (p1_import.energy_kwh - p1_export.energy_kwh) - (
        alt_import.energy_kwh - alt_export.energy_kwh
    )
    return kwh + 0.0, None


def meter_basis_eur(kwh: float | None, price: float | None) -> float | None:
    """Priced value of the difference (kWh x import price); None when unknown."""
    if kwh is None or price is None:
        return None
    return kwh * price + 0.0


def _counter_delta(pair: Any) -> float | None:
    """Return ``end - start`` of a ``(start_kwh, end_kwh)`` pair, or None."""
    if not isinstance(pair, (tuple, list)) or len(pair) != 2:
        return None
    for value in pair:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        if not math.isfinite(value):
            return None
    return float(pair[1]) - float(pair[0])


def counter_meter_basis_diff(
    p1_import: Any, p1_export: Any, inv_import: Any, inv_export: Any
) -> tuple[float | None, str | None]:
    """Daily meter basis from cumulative counters; positive means P1 reads more.

    Each argument is a ``(start_kwh, end_kwh)`` pair of a cumulative counter, or
    None. Returns ``(kwh, reason)``: ``(None, "no_counter")`` when any pair is
    missing or non-finite, ``(None, "counter_reset")`` when any end is below its
    start (reset or replacement). Never a made-up zero; an all-zero delta day is
    a real 0.0. The sign is kept, no clamp.

    Counter resolution is 0.1 kWh, so one day carries up to 0.4 kWh of
    quantisation noise (four counters). Measurement only: nothing here feeds
    control, the reserve, the floor or any learner.
    """
    deltas = [
        _counter_delta(pair) for pair in (p1_import, p1_export, inv_import, inv_export)
    ]
    if any(delta is None for delta in deltas):
        return None, REASON_NO_COUNTER
    if any(delta < 0 for delta in deltas):
        return None, REASON_COUNTER_RESET
    d_p1_in, d_p1_out, d_inv_in, d_inv_out = deltas
    return (d_p1_in - d_p1_out) - (d_inv_in - d_inv_out) + 0.0, None
