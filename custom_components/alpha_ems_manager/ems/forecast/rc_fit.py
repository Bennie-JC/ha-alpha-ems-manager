"""RC thermal fit from free-cooling periods (pure, numpy only).

``fit_rc`` estimates the decay ``a = exp(-dt/RC)`` of the indoor
temperature towards the outdoor temperature from windows where the airco
is off, and returns ``c = 1 - a`` (the ``AircoLoad`` dynamics are
``T[t+1] = a*T[t] + b*(q_heat - q_cool) + c*T_out``). The caller passes
the indoor samples and the observed outdoor buffer; ``None`` or NaN marks
a missing sample. The ``b*COP`` product is out of scope.

Method: inside each window (a contiguous run of at least ``MIN_WINDOW_H``
hours with the airco below ``AIRCO_OFF_KW`` and no missing sample) the
regression ``T_in[t+1] - T_in[t] = c * (T_out[t] - T_in[t])`` is solved
through the origin over all windows together, so ``a = 1 - c``.

Limitation: occupancy and solar gain heat the house without the airco
and bias the fit (usually towards a larger ``a``).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

AIRCO_OFF_KW = 0.05
MIN_WINDOW_H = 3.0
MIN_WINDOWS = 3
MIN_TOTAL_H = 24.0
A_MIN = 0.5
A_MAX = 0.999


@dataclass(frozen=True)
class RcFit:
    """Fitted per-step decay ``a`` and ``c = 1 - a``."""

    a: float
    c: float


def _ok(v: float | None) -> bool:
    return v is not None and math.isfinite(v)


def _windows(
    indoor: Sequence[float | None],
    outdoor: Sequence[float | None],
    airco_kw: Sequence[float | None],
    min_steps: int,
) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    start: int | None = None
    n = len(indoor)
    for i in range(n + 1):
        good = (
            i < n
            and _ok(indoor[i])
            and _ok(outdoor[i])
            and _ok(airco_kw[i])
            and airco_kw[i] < AIRCO_OFF_KW
        )
        if good and start is None:
            start = i
        elif not good and start is not None:
            if i - start >= min_steps:
                out.append((start, i))
            start = None
    return out


def fit_rc(
    indoor: Sequence[float | None],
    outdoor: Sequence[float | None],
    airco_kw: Sequence[float | None],
    step_hours: float,
) -> RcFit | None:
    """Fit ``a`` and ``c = 1 - a``; ``None`` when the data is insufficient."""
    if not (math.isfinite(step_hours) and step_hours > 0):
        raise ValueError(f"step_hours must be > 0, got {step_hours!r}")
    if not (len(indoor) == len(outdoor) == len(airco_kw)):
        raise ValueError("indoor, outdoor and airco_kw must have equal length")
    min_steps = max(2, math.ceil(MIN_WINDOW_H / step_hours - 1e-9))
    wins = _windows(indoor, outdoor, airco_kw, min_steps)
    if len(wins) < MIN_WINDOWS:
        return None
    if sum(e - s for s, e in wins) * step_hours < MIN_TOTAL_H - 1e-9:
        return None
    sxy = sxx = 0.0
    for s, e in wins:
        for t in range(s, e - 1):
            x = outdoor[t] - indoor[t]
            sxy += x * (indoor[t + 1] - indoor[t])
            sxx += x * x
    if sxx <= 0.0:
        return None
    c = sxy / sxx
    a = 1.0 - c
    if not (A_MIN < a < A_MAX):
        return None
    return RcFit(a=a, c=1.0 - a)
