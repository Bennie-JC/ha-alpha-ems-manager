"""Per-quarter meter-basis difference: P1 net import minus inverter grid net import.

Pure arithmetic over closed quarter integrals. Measurement only: nothing here
feeds control, the reserve, the floor or any learner.
"""

from __future__ import annotations

from typing import Any

from ...quarter import MIN_QUARTER_COVERAGE

REASON_NO_ALT_SOURCE = "no_alt_source"
REASON_LOW_COVERAGE = "low_coverage"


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
