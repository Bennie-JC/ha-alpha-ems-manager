"""Pure plausibility check of the house-load expectation per track.

No Home Assistant import and no I/O. Inputs are plain values: the ``includes``
sets (which components each day's expectation contains), kWh totals and the
30-day mean of daily totals. The result holds aggregates only.

Rules:
1. Today and tomorrow must use the same ``includes`` set (hard).
2. Base-only today/tomorrow ratio must lie in ``[RATIO_MIN, RATIO_MAX]``.
3. Each day total incl. EV warns above ``TOTAL_WARN_FACTOR`` and fails above
   ``TOTAL_FAIL_FACTOR`` times the 30-day mean, so a heavy charging day
   (about 2x) passes.

The thresholds are reasoned from the forecast error, not measured: keep them
as named constants.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass

RATIO_MIN = 0.6
RATIO_MAX = 1.7
TOTAL_WARN_FACTOR = 2.5
TOTAL_FAIL_FACTOR = 3.0

OK = "ok"
WARN = "warn"
FAIL = "fail"


@dataclass(frozen=True)
class PlausibilityResult:
    status: str
    failures: tuple[str, ...]
    warnings: tuple[str, ...]
    base_ratio: float | None


def _total_level(total: float, mean: float | None, day: str, fails, warns) -> None:
    if mean is None or mean <= 0:
        return
    if total > TOTAL_FAIL_FACTOR * mean:
        fails.append(f"{day}_total_above_fail_factor")
    elif total > TOTAL_WARN_FACTOR * mean:
        warns.append(f"{day}_total_above_warn_factor")


def check_plausibility(
    *,
    today_includes: Collection[str],
    tomorrow_includes: Collection[str],
    base_today_kwh: float,
    base_tomorrow_kwh: float,
    total_today_kwh: float,
    total_tomorrow_kwh: float,
    mean_30d_kwh: float | None,
) -> PlausibilityResult:
    """Return ok/warn/fail with reason codes for one decision moment."""
    fails: list[str] = []
    warns: list[str] = []

    if set(today_includes) != set(tomorrow_includes):
        fails.append("includes_differ")

    ratio: float | None = None
    if base_tomorrow_kwh > 0:
        ratio = base_today_kwh / base_tomorrow_kwh
        if ratio < RATIO_MIN or ratio > RATIO_MAX:
            fails.append("base_ratio_out_of_range")
    elif base_today_kwh > 0:
        fails.append("base_ratio_out_of_range")

    _total_level(total_today_kwh, mean_30d_kwh, "today", fails, warns)
    _total_level(total_tomorrow_kwh, mean_30d_kwh, "tomorrow", fails, warns)

    status = FAIL if fails else WARN if warns else OK
    return PlausibilityResult(status, tuple(fails), tuple(warns), ratio)
