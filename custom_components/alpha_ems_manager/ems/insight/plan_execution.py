"""Plan-versus-execution record per quarter (pure, no HA imports).

Compares the planned battery AC energy of a quarter with the energy measured
from the flow samples of that quarter. Sign convention: charge positive.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

QUARTER = timedelta(minutes=15)
RING_SIZE = 96
_PLAN_KEEP = 8


def _floor(moment: datetime) -> datetime:
    moment = moment.astimezone(UTC)
    return moment.replace(minute=moment.minute // 15 * 15, second=0, microsecond=0)


@dataclass(frozen=True)
class QuarterTrace:
    """One closed quarter: planned versus measured battery AC energy."""

    slot_start: datetime
    planned_battery_kwh: float
    measured_battery_kwh: float | None
    samples: int


@dataclass
class PlanExecutionTrace:
    """Collects plans and flow samples and keeps a bounded ring of traces."""

    traces: deque[QuarterTrace] = field(default_factory=lambda: deque(maxlen=RING_SIZE))
    _planned: dict[datetime, float] = field(default_factory=dict)
    _slot: datetime | None = None
    _samples: int = 0
    _kwh: float = 0.0
    _last: tuple[datetime, float] | None = None

    def plan(self, slot_start: datetime, kwh: float) -> None:
        """Record (or replace) the planned net battery AC kWh of a quarter."""
        self._planned[_floor(slot_start)] = float(kwh)
        for old in sorted(self._planned)[:-_PLAN_KEEP]:
            if old != self._slot:
                del self._planned[old]

    def sample(
        self, now: datetime, charge_w: float | None, discharge_w: float | None
    ) -> None:
        """Add one flow sample; a sample in a new quarter closes the old one."""
        if charge_w is None and discharge_w is None:
            return
        self.close(now)
        slot = _floor(now)
        net_w = (charge_w or 0.0) - (discharge_w or 0.0)
        if self._slot is None:
            self._slot = slot
        if self._last is not None:
            dt_h = (now - self._last[0]).total_seconds() / 3600.0
            if dt_h > 0:
                self._kwh += self._last[1] * dt_h / 1000.0
        self._last = (now, net_w)
        self._samples += 1

    def close(self, now: datetime) -> QuarterTrace | None:
        """Emit the open quarter when ``now`` lies in a later one."""
        if self._slot is None or _floor(now) <= self._slot:
            return None
        slot = self._slot
        planned = self._planned.pop(slot, None)
        trace = None
        if planned is not None:
            measured = None
            if self._samples >= 2 and self._last is not None:
                # Hold the last sample to the quarter end (left Riemann).
                tail_h = (slot + QUARTER - self._last[0]).total_seconds() / 3600.0
                measured = self._kwh + self._last[1] * max(tail_h, 0.0) / 1000.0
            trace = QuarterTrace(slot, planned, measured, self._samples)
            self.traces.append(trace)
        self._slot = None
        self._samples = 0
        self._kwh = 0.0
        self._last = None
        return trace

    def summary(self) -> dict[str, Any]:
        """Aggregates over the ring; numbers only."""
        measured = [
            t.measured_battery_kwh - t.planned_battery_kwh
            for t in self.traces
            if t.measured_battery_kwh is not None
        ]
        n = len(measured)
        return {
            "quarters": len(self.traces),
            "mean_abs_deviation_kwh": sum(abs(d) for d in measured) / n if n else 0.0,
            "mean_signed_bias_kwh": sum(measured) / n if n else 0.0,
            "unmeasured_quarters": len(self.traces) - n,
        }
