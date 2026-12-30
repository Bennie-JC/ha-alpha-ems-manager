"""Clear or cloudy day class from the PV actuals alone (pure Python, shadow).

The class never looks at the forecast, so it cannot be tuned to the error it is
meant to explain. Roughness is the sum of the absolute step changes between
consecutive valid daylight quarters divided by the sum of those quarters.
"""

from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise

CLOUDY_ROUGHNESS = 0.3  # first guess; to be checked against the class counts
MIN_DAYLIGHT_QUARTERS = 8
VALID_STATUS = "valid"


def day_roughness(
    actual: Sequence[float | None],
    daylight: Sequence[bool],
    status: Sequence[str],
) -> tuple[float | None, int]:
    """Return (roughness, valid daylight quarter count); None without a base."""
    values = [
        a
        for a, d, s in zip(actual, daylight, status, strict=False)
        if d and s == VALID_STATUS and a is not None
    ]
    total = sum(values)
    if len(values) < MIN_DAYLIGHT_QUARTERS or total <= 0.0:
        return None, len(values)
    steps = sum(abs(b - a) for a, b in pairwise(values))
    return steps / total, len(values)


def classify_day(
    actual: Sequence[float | None],
    daylight: Sequence[bool],
    status: Sequence[str],
) -> str:
    """Return ``clear``, ``cloudy`` or ``unknown`` (too few valid daylight quarters)."""
    roughness, _count = day_roughness(actual, daylight, status)
    if roughness is None:
        return "unknown"
    return "cloudy" if roughness >= CLOUDY_ROUGHNESS else "clear"
