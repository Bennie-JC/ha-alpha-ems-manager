"""Reject single false boiler temperature readings.

A pure, stateful filter. A new sample that lies more than ``jump_k`` away from
the median of the last accepted samples is held back as pending. A real level
change (restart after an outage, a heat-up step, a sensor swap) is accepted
once ``agree_n`` consecutive held-back samples agree within ``agree_k`` of each
other. Until ``window`` samples are accepted, every sample is taken as is.
"""

from __future__ import annotations

import math
from statistics import median
from typing import Any

from ...const import (
    BOILER_TEMP_AGREE_K,
    BOILER_TEMP_FILTER_SAMPLES,
    BOILER_TEMP_JUMP_K,
)


class BoilerTempFilter:
    """Median-of-N reference with a jump limit and a pending-accept rule."""

    def __init__(
        self,
        *,
        jump_k: float = BOILER_TEMP_JUMP_K,
        window: int = BOILER_TEMP_FILTER_SAMPLES,
        agree_k: float = BOILER_TEMP_AGREE_K,
    ) -> None:
        self._jump_k = jump_k
        self._window = window
        self._agree_k = agree_k
        self._accepted: list[float] = []
        self._pending: list[float] = []
        self._last_stamp: Any = None
        self._accepted_count = 0

    @property
    def accepted_count(self) -> int:
        """How many samples were accepted so far (never held-back or repeated).

        A repeated ``stamp`` does not add to it, so a reader that compares it
        with its last seen value credits each accepted sample exactly once,
        whichever caller fed it. Read-only: the filtered values do not depend
        on it.
        """
        return self._accepted_count

    @property
    def value(self) -> float | None:
        """The newest accepted sample, or ``None`` before the first one."""
        return self._accepted[-1] if self._accepted else None

    def update(self, sample: Any, stamp: Any = None) -> float | None:
        """Feed one sample; return the filtered value (newest accepted)."""
        if isinstance(sample, bool) or not isinstance(sample, (int, float)):
            return self.value
        value = float(sample)
        if not math.isfinite(value):
            return self.value
        if stamp is not None:
            if stamp == self._last_stamp:
                return self.value
            self._last_stamp = stamp
        if len(self._accepted) < self._window:
            self._accepted.append(value)
            self._accepted_count += 1
            return value
        if abs(value - median(self._accepted)) <= self._jump_k:
            self._accepted = [*self._accepted[1:], value]
            self._pending = []
            self._accepted_count += 1
            return value
        self._pending = [*self._pending, value][-self._window :]
        if (
            len(self._pending) >= self._window
            and max(self._pending) - min(self._pending) <= self._agree_k
        ):
            self._accepted = list(self._pending)
            self._pending = []
            self._accepted_count += 1
            return value
        return self.value
