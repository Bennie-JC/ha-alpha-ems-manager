"""Capacity trend with an uncertainty band and a bounded wear raise (pure).

Capacity read from SoC against the measured energy has about +-2 % noise, so
only a large, sustained fall is evidence. One estimate per closed day comes
from the wear exposure buckets (measured energy over the absolute SoC swing,
relative to the configured capacity). The band is the median of the recent
days plus/minus the larger of ``NOISE_BAND`` and twice the standard error.

The raise applies only when the whole band lies below what the fade model
expects, after ``MIN_CYCLES`` equivalent cycles, in steps of ``RAISE_STEP`` and
at most one step per day. It clears with hysteresis, a reversal on the next day
needs double the margin, and it expires when the evidence goes stale. The
factor is an input of the wear stress factor (``ems.optimizer.wear_model``),
clamped there to 1.0..``RAISE_MAX`` together with the stress; it is not a second
multiplier. Nothing here reads plan outcomes.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping
from datetime import date
from typing import Any

from .accounting import equivalent_cycles

RAISE_MIN = 1.0
RAISE_MAX = 2.0
RAISE_STEP = 0.05
#: Equivalent cycles over the window before any evidence counts.
MIN_CYCLES = 50.0
#: Days with an estimate needed, and the most recent ones used.
MIN_DAYS = 14
RECENT_DAYS = 30
#: A day needs at least this absolute SoC swing to give an estimate.
MIN_DAY_SOC_STEP_PCT = 20.0
#: Smallest half width of the band (the +-2 % measurement noise).
NOISE_BAND = 0.02
#: Capacity fraction lost per equivalent cycle that the model expects (synthetic).
EXPECTED_FADE_PER_CYCLE = 0.00002
#: Margin of the band edge below the expectation before the raise clears.
HYSTERESIS = 0.01
#: Evidence older than this many days no longer supports a raise.
STALE_DAYS = 14

STATUS_INSUFFICIENT = "insufficient_evidence"
STATUS_OK = "ok"
STATUS_RAISING = "raising"
STATUS_STALE = "stale"


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def clamp_factor(value: float) -> float:
    """The factor within RAISE_MIN..RAISE_MAX."""
    return min(RAISE_MAX, max(RAISE_MIN, value))


def day_ratio(bucket: Mapping[str, Any], capacity_kwh: float) -> float | None:
    """Capacity fraction one day indicates, or None when the day is too thin."""
    energy = _num(bucket.get("energy_kwh"))
    swing = _num(bucket.get("soc_step_pct"))
    if energy is None or swing is None or swing < MIN_DAY_SOC_STEP_PCT:
        return None
    return energy / (swing / 100.0) / capacity_kwh


def band(ratios: list[float]) -> tuple[float, float, float]:
    """``(low, median, high)`` of ``ratios`` (not empty)."""
    mid = statistics.median(ratios)
    mad = statistics.median([abs(r - mid) for r in ratios])
    sem = 1.4826 * mad / math.sqrt(len(ratios))
    half = max(NOISE_BAND, 2.0 * sem)
    return mid - half, mid, mid + half


class CapacityTrendState:
    """The raise factor and its history; round-trips as a runtime section."""

    def __init__(self) -> None:
        self.factor = RAISE_MIN
        self.last_eval_day: str | None = None
        self.last_change_day: str | None = None
        self.last_direction = 0
        self.evidence_day: str | None = None
        self.status = STATUS_INSUFFICIENT
        self.band: dict[str, float] | None = None
        self.expected: float | None = None
        self.cycles: float | None = None

    def raise_factor(self, today: date | None = None) -> float | None:
        """The factor in force; None below the minimum evidence.

        A raise whose evidence is older than ``STALE_DAYS`` is not in force.
        """
        if self.status == STATUS_INSUFFICIENT:
            return None
        if today is not None and self.factor > RAISE_MIN:
            seen = _day(self.evidence_day)
            if seen is None or (today - seen).days > STALE_DAYS:
                return RAISE_MIN
        return clamp_factor(self.factor)

    def update(
        self,
        today: date,
        days: Mapping[str, Mapping[str, Any]],
        capacity_kwh: float | None,
    ) -> bool:
        """Re-evaluate once per day from closed days; True when changed."""
        key = today.isoformat()
        if self.last_eval_day == key:
            return False
        self.last_eval_day = key
        capacity = _num(capacity_kwh)
        if capacity is None or capacity <= 0:
            return self._insufficient()
        closed = {d: b for d, b in days.items() if (_day(d) or today) < today}
        throughput = sum(_num(b.get("throughput_kwh")) or 0.0 for b in closed.values())
        self.cycles = equivalent_cycles(throughput, capacity)
        ratios: list[tuple[str, float]] = []
        for d in sorted(closed):
            r = day_ratio(closed[d], capacity)
            if r is not None:
                ratios.append((d, r))
        if (self.cycles or 0.0) < MIN_CYCLES or len(ratios) < MIN_DAYS:
            return self._insufficient()
        recent = ratios[-RECENT_DAYS:]
        low, mid, high = band([r for _, r in recent])
        self.evidence_day = recent[-1][0]
        self.expected = max(0.0, 1.0 - EXPECTED_FADE_PER_CYCLE * (self.cycles or 0.0))
        self.band = {"low": low, "median": mid, "high": high}
        stale = (today - date.fromisoformat(self.evidence_day)).days > STALE_DAYS
        if stale:
            self.factor = RAISE_MIN
            self.status = STATUS_STALE
            return True
        self._step(today, high)
        self.status = STATUS_RAISING if self.factor > RAISE_MIN else STATUS_OK
        return True

    def _insufficient(self) -> bool:
        changed = self.status != STATUS_INSUFFICIENT or self.factor != RAISE_MIN
        self.status = STATUS_INSUFFICIENT
        self.factor = RAISE_MIN
        self.last_direction = 0
        return changed

    def _step(self, today: date, high: float) -> None:
        expected = self.expected or 0.0
        if self.last_change_day == today.isoformat():
            return
        direction = 0
        if high < expected:
            direction = 1
        elif high >= expected + HYSTERESIS and self.factor > RAISE_MIN:
            direction = -1
        if direction == 0:
            return
        last = _day(self.last_change_day)
        recent_flip = (
            self.last_direction not in (0, direction)
            and last is not None
            and (today - last).days <= 1
        )
        if recent_flip:
            # A reversal on the next day needs double the evidence.
            if direction > 0 and not high < expected - HYSTERESIS:
                return
            if direction < 0 and not high >= expected + 2 * HYSTERESIS:
                return
        new = clamp_factor(self.factor + direction * RAISE_STEP)
        if new == self.factor:
            return
        self.factor = new
        self.last_direction = direction
        self.last_change_day = today.isoformat()

    def diagnostics(self, today: date | None = None) -> dict[str, Any]:
        """Report block: status, band, expectation and the factor in force."""
        return {
            "status": self.status,
            "factor": self.raise_factor(today),
            "stored_factor": self.factor,
            "band": None if self.band is None else dict(self.band),
            "expected_ratio": self.expected,
            "equivalent_cycles": self.cycles,
            "min_cycles": MIN_CYCLES,
            "evidence_day": self.evidence_day,
            "last_change_day": self.last_change_day,
            "raise_max": RAISE_MAX,
        }

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe section."""
        return {
            "factor": self.factor,
            "last_eval_day": self.last_eval_day,
            "last_change_day": self.last_change_day,
            "last_direction": self.last_direction,
            "evidence_day": self.evidence_day,
            "status": self.status,
            "band": None if self.band is None else dict(self.band),
            "expected": self.expected,
            "cycles": self.cycles,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> CapacityTrendState:
        """Restore a section; anything malformed falls back to the default."""
        state = cls()
        if not isinstance(raw, dict):
            return state
        factor = _num(raw.get("factor"))
        state.factor = RAISE_MIN if factor is None else clamp_factor(factor)
        for name in ("last_eval_day", "last_change_day", "evidence_day"):
            value = raw.get(name)
            setattr(state, name, value if _day(value) is not None else None)
        direction = raw.get("last_direction")
        state.last_direction = direction if direction in (-1, 0, 1) else 0
        status = raw.get("status")
        if status in (STATUS_INSUFFICIENT, STATUS_OK, STATUS_RAISING, STATUS_STALE):
            state.status = status
        stored_band = raw.get("band")
        if isinstance(stored_band, dict):
            parsed = {k: _num(stored_band.get(k)) for k in ("low", "median", "high")}
            if all(v is not None for v in parsed.values()):
                state.band = {k: float(v) for k, v in parsed.items()}  # type: ignore[arg-type]
        state.expected = _num(raw.get("expected"))
        state.cycles = _num(raw.get("cycles"))
        return state
