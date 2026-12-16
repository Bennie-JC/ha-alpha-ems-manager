"""Plan-versus-execution record per quarter (pure, no HA imports).

Compares the planned battery AC energy of a quarter with the energy measured
from the flow samples of that quarter. Sign convention: charge positive.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from statistics import median
from typing import Any

QUARTER = timedelta(minutes=15)
RING_SIZE = 96
_PLAN_KEEP = 8
#: A sample answers the command when the battery is within this share of it.
_RESPONSE_TOLERANCE = 0.1
_RESPONSE_FLOOR_KW = 0.01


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
    #: Charge positive; only when the live selector published an LP step.
    commanded_battery_kw: float | None = None
    measured_battery_kw: float | None = None
    #: Grid import positive, export negative.
    measured_grid_kw: float | None = None
    first_response_s: float | None = None


@dataclass(frozen=True)
class UnplannedQuarter:
    """A closed quarter that had flow samples but no plan (wear exposure only)."""

    slot_start: datetime
    #: Mean net battery power over the samples, charge positive.
    measured_battery_kw: float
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
    _commands: dict[datetime, tuple[datetime, float]] = field(default_factory=dict)
    _net_w_sum: float = 0.0
    _grid_w_sum: float = 0.0
    _grid_n: int = 0
    _response_s: float | None = None
    #: The last quarter closed without a plan; see ``take_unplanned``.
    last_unplanned: UnplannedQuarter | None = None

    def take_unplanned(self) -> UnplannedQuarter | None:
        """Return the last unplanned closed quarter once, then ``None``."""
        unplanned, self.last_unplanned = self.last_unplanned, None
        return unplanned

    def command(self, now: datetime, battery_kw: float | None) -> None:
        """Record the battery power (kW, charge positive) published for now."""
        if battery_kw is None:
            return
        slot = _floor(now)
        known = self._commands.get(slot)
        if known is not None and known[1] == battery_kw:
            return
        self._commands[slot] = (now, float(battery_kw))
        if slot == self._slot:
            self._response_s = None
        for old in sorted(self._commands)[:-_PLAN_KEEP]:
            del self._commands[old]

    def plan(self, slot_start: datetime, kwh: float) -> None:
        """Record (or replace) the planned net battery AC kWh of a quarter."""
        self._planned[_floor(slot_start)] = float(kwh)
        for old in sorted(self._planned)[:-_PLAN_KEEP]:
            if old != self._slot:
                del self._planned[old]

    def sample(
        self,
        now: datetime,
        charge_w: float | None,
        discharge_w: float | None,
        grid_import_w: float | None = None,
        grid_export_w: float | None = None,
    ) -> QuarterTrace | None:
        """Add one flow sample; a sample in a new quarter closes the old one.

        Returns the closed ``QuarterTrace`` when a quarter closed, else ``None``.
        """
        if charge_w is None and discharge_w is None:
            return None
        closed = self.close(now)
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
        self._net_w_sum += net_w
        if grid_import_w is not None or grid_export_w is not None:
            self._grid_w_sum += (grid_import_w or 0.0) - (grid_export_w or 0.0)
            self._grid_n += 1
        command = self._commands.get(slot)
        if command is not None and self._response_s is None and now >= command[0]:
            target = command[1]
            band = max(abs(target) * _RESPONSE_TOLERANCE, _RESPONSE_FLOOR_KW)
            if abs(net_w / 1000.0 - target) <= band:
                self._response_s = (now - max(command[0], slot)).total_seconds()
        return closed

    def close(self, now: datetime) -> QuarterTrace | None:
        """Emit the open quarter when ``now`` lies in a later one."""
        if self._slot is None or _floor(now) <= self._slot:
            return None
        slot = self._slot
        planned = self._planned.pop(slot, None)
        trace = None
        self.last_unplanned = None
        if planned is None and self._samples >= 1:
            self.last_unplanned = UnplannedQuarter(
                slot, self._net_w_sum / self._samples / 1000.0, self._samples
            )
        if planned is not None:
            measured = None
            if self._samples >= 1 and self._last is not None:
                # Hold the last sample to the quarter end (left Riemann).
                tail_h = (slot + QUARTER - self._last[0]).total_seconds() / 3600.0
                measured = self._kwh + self._last[1] * max(tail_h, 0.0) / 1000.0
            command = self._commands.get(slot)
            trace = QuarterTrace(
                slot,
                planned,
                measured,
                self._samples,
                commanded_battery_kw=command[1] if command else None,
                measured_battery_kw=(
                    self._net_w_sum / self._samples / 1000.0 if self._samples else None
                ),
                measured_grid_kw=(
                    self._grid_w_sum / self._grid_n / 1000.0 if self._grid_n else None
                ),
                first_response_s=self._response_s if command else None,
            )
            self.traces.append(trace)
        self._commands.pop(slot, None)
        self._net_w_sum = 0.0
        self._grid_w_sum = 0.0
        self._grid_n = 0
        self._response_s = None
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
        errors = [
            abs(t.measured_battery_kw - t.commanded_battery_kw)
            for t in self.traces
            if t.measured_battery_kw is not None and t.commanded_battery_kw is not None
        ]
        grid = [
            t.measured_grid_kw for t in self.traces if t.measured_grid_kw is not None
        ]
        responses = [
            t.first_response_s for t in self.traces if t.first_response_s is not None
        ]
        return {
            "quarters": len(self.traces),
            "mean_abs_deviation_kwh": sum(abs(d) for d in measured) / n if n else 0.0,
            "mean_signed_bias_kwh": sum(measured) / n if n else 0.0,
            "unmeasured_quarters": len(self.traces) - n,
            "mean_abs_power_error_kw": sum(errors) / len(errors) if errors else None,
            "mean_grid_kw": sum(grid) / len(grid) if grid else None,
            "median_first_response_s": median(responses) if responses else None,
        }
