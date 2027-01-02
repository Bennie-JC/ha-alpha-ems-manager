"""Cap estimated import prices at the same position one day earlier (pure Python).

``cap_estimated_prices`` lowers an ESTIMATED quarter (index ``i >=
supplier_steps``) to the price ``steps_per_day`` quarters earlier when that
reference is a published quarter (``0 <= i - steps_per_day < supplier_steps``).
Published quarters are never changed. The snapshot build calls it behind its
default-off option.

The series need not start at local midnight (the running-day plan starts
mid-day): because it is a contiguous 15-minute grid, ``i - 96`` is the same
time of day whatever the first quarter's alignment is.

Design choice: the cap acts on the price series the LP sees, so it limits the
charge hurdle and the discharge value on estimated quarters and, through
``outlook.import_prices``, the terminal value. A day-earlier reference is used
rather than p25 because it is deterministic.

Non-finite values (NaN, inf) in the estimate or the reference pass through
untouched. The input is never mutated.
"""

from __future__ import annotations

import math
from collections.abc import Sequence


def cap_estimated_prices(
    imports: Sequence[float],
    supplier_steps: int,
    steps_per_day: int = 96,
) -> tuple[list[float], int]:
    """Return ``(capped, n_capped)``; ``n_capped`` counts quarters lowered."""
    capped = list(imports)
    n = len(capped)
    steps = min(int(supplier_steps), n)
    if steps <= 0 or steps >= n or steps_per_day <= 0:
        return capped, 0
    n_capped = 0
    for i in range(steps, n):
        ref_idx = i - steps_per_day
        if not 0 <= ref_idx < steps:
            continue
        value = imports[i]
        ref = imports[ref_idx]
        if not (math.isfinite(value) and math.isfinite(ref)):
            continue
        if value > ref:
            capped[i] = ref
            n_capped += 1
    return capped, n_capped


def _mean4(values: Sequence[float]) -> float | None:
    finite = [v for v in values if math.isfinite(v)]
    return round(sum(finite) / len(finite), 4) if finite else None


def estimated_cap_shadow(
    imports: Sequence[float],
    supplier_steps: int,
    steps_per_day: int = 96,
) -> dict[str, float | int | None] | None:
    """Read-only figures of what the cap would do on the UNCAPPED series.

    Scalars only, rounded to 4 decimals. ``None`` when there are no estimated
    quarters. ``reference_mean_eur_kwh`` is the mean of the published day-earlier
    prices that serve as reference (``None`` when no estimated quarter has one).
    It steers nothing, whether the option is on or off.
    """
    n = len(imports)
    steps = min(max(int(supplier_steps), 0), n)
    if steps >= n:
        return None
    estimated = list(imports[steps:])
    capped, lowered = cap_estimated_prices(imports, steps, steps_per_day)
    refs = [
        imports[i - steps_per_day]
        for i in range(steps, n)
        if 0 <= i - steps_per_day < steps
    ]
    return {
        "estimated_quarters": len(estimated),
        "estimated_mean_eur_kwh": _mean4(estimated),
        "capped_mean_eur_kwh": _mean4(capped[steps:]),
        "reference_mean_eur_kwh": _mean4(refs),
        "quarters_lowered": lowered,
    }
