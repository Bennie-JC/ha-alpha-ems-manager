"""Energy delivered by a running charge session since the SoC reading.

Pure standard-library code. The tracker integrates the measured car power per
cycle (each interval capped at five minutes) from the later of the moment the
session started and the moment of the SoC reading. It lives in memory only: after
a restart it starts at 0, which can only over-plan, never under-plan.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

#: One interval never counts for more than this, so a gap does not invent energy.
MAX_INTERVAL_S = 300.0
#: The anchor may jitter by the rounding of the SoC age; a bigger jump is a new reading.
_ANCHOR_TOLERANCE_S = 60.0


def session_anchor(
    running_since: datetime, now: datetime, soc_age_min: float | None
) -> datetime:
    """Start of the integral: the later of the session start and the SoC reading."""
    if soc_age_min is None or not math.isfinite(soc_age_min):
        return running_since
    return max(running_since, now - timedelta(minutes=max(0.0, soc_age_min)))


@dataclass
class RunningEnergy:
    """Accumulates delivered grid kWh of one running session."""

    anchor: datetime | None = None
    last: datetime | None = None
    kwh: float = 0.0

    def reset(self) -> None:
        self.anchor = self.last = None
        self.kwh = 0.0

    def update(
        self,
        now: datetime,
        running_since: datetime | None,
        power_kw: float | None,
        soc_age_min: float | None,
    ) -> float:
        """Delivered kWh since the anchor; 0 when no session runs."""
        if running_since is None:
            self.reset()
            return 0.0
        anchor = session_anchor(running_since, now, soc_age_min)
        if (
            self.anchor is None
            or self.last is None
            or (anchor - self.anchor).total_seconds() > _ANCHOR_TOLERANCE_S
            or now < self.last
        ):
            # New session or a newer SoC reading: count from here.
            self.anchor, self.last, self.kwh = anchor, now, 0.0
            return 0.0
        seconds = min((now - self.last).total_seconds(), MAX_INTERVAL_S)
        if (
            power_kw is not None
            and not isinstance(power_kw, bool)
            and math.isfinite(power_kw)
            and power_kw > 0
        ):
            self.kwh += power_kw * seconds / 3600.0
        self.last = now
        return self.kwh
