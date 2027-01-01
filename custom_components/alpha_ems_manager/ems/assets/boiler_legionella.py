"""Weekly legionella rule for the boiler buffer (pure arithmetic, no steering).

Rule: at least one heat-up to ``BOILER_LEGIONELLA_MIN_C`` (60 C) within every
7-day window. The due step handed to ``BoilerBufferLoad.legionella_by_step``
must be physically reachable at full power, otherwise the load constructor
raises ``ValueError``. An unknown or overdue last cycle therefore yields the
earliest reachable step, never an infeasible step 1.

Standard library plus the ``..forecast.thermal`` COP helper only. The dynamics
mirror ``BoilerBufferLoad._next_temp``; a consistency test guards against drift.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Collection, Mapping, Sequence
from datetime import date, datetime, timedelta, tzinfo

from ...const import BOILER_ELEMENT_EFFICIENCY
from ..forecast.thermal import DEFAULT_COP_HEATING, CopParams, cop_heating

LEGIONELLA_MIN_C = 60.0
LEGIONELLA_WINDOW = timedelta(days=7)
_WATER_KWH_PER_L_K = 4.186 / 3600.0
_TOL = 1e-9


def earliest_reachable_step(
    *,
    start_temp_c: float,
    target_c: float,
    step_hours: float,
    power_max_kw: float,
    volume_l: float,
    loss_per_step: float,
    t_amb_c: Sequence[float],
    draw_kwh_th: Sequence[float],
    max_steps: int | None = None,
    cop_heating_params: CopParams = DEFAULT_COP_HEATING,
    element_steps: Collection[int] = frozenset(),
) -> int | None:
    """First step k (1-based) where full power reaches ``target_c``, else None.

    Step 1 when the start temperature already meets the target. The search
    covers ``max_steps`` steps (default: the length of ``t_amb_c``). Steps
    (0-based) in ``element_steps`` heat with the element at
    ``BOILER_ELEMENT_EFFICIENCY``; every other step uses the heat-pump COP.
    """
    n = len(t_amb_c) if max_steps is None else min(max_steps, len(t_amb_c))
    n = min(n, len(draw_kwh_th))
    if start_temp_c >= target_c - _TOL:
        return 1
    cap = volume_l * _WATER_KWH_PER_L_K
    temp = start_temp_c
    for t in range(n):
        eff = (
            BOILER_ELEMENT_EFFICIENCY
            if t in element_steps
            else cop_heating(t_amb_c[t], cop_heating_params)
        )
        heat = eff * power_max_kw * step_hours - draw_kwh_th[t]
        temp = temp - loss_per_step * (temp - t_amb_c[t]) + heat / cap
        if temp >= target_c - _TOL:
            return t + 1
    return None


def next_cycle_due(last_cycle: datetime | None) -> datetime | None:
    """Last cycle plus 7 days, or None when the last cycle is unknown."""
    if last_cycle is None:
        return None
    return last_cycle + LEGIONELLA_WINDOW


def legionella_by_step(
    last_cycle: datetime | None,
    now: datetime,
    step_minutes: float,
    earliest_reachable: int | None,
    horizon_steps: int,
) -> int | None:
    """Step by which the next cycle must be reached: max(rule, reachable).

    Unknown or overdue last cycle gives rule step 1, so the result is the
    earliest reachable step. None when the target cannot be reached, or the
    due step lies beyond the horizon (no constraint needed in this plan).
    """
    if earliest_reachable is None or step_minutes <= 0:
        return None
    due = next_cycle_due(last_cycle)
    if due is None or due <= now:
        rule = 1
    else:
        rule = max(1, math.ceil((due - now) / timedelta(minutes=step_minutes)))
    step = max(rule, earliest_reachable)
    if step > horizon_steps:
        return None
    return step


def schedule_has_cycle(
    temps: Sequence[float], by_step: int, min_c: float = LEGIONELLA_MIN_C
) -> bool:
    """Whether ``temps`` (T[0..n]) reaches ``min_c`` at some step <= by_step."""
    return any(t >= min_c - _TOL for t in temps[: by_step + 1])


#: A recognised run needs at least this much time above 60 C.
LEGIONELLA_MIN_ABOVE = timedelta(minutes=30)
#: A reading at or below 60 C closes a run only when it lasts longer than this.
LEGIONELLA_CLOSE_GRACE = timedelta(minutes=10)
#: Peak a real run must reach (a plateau at exactly 60 is not a cycle).
LEGIONELLA_MIN_PEAK_C = 61.0
#: A gap between samples longer than this closes the run unfinished.
LEGIONELLA_MAX_GAP = timedelta(minutes=30)
#: Persisted run windows kept (oldest dropped).
LEGIONELLA_MAX_WINDOWS = 26


def _parse_time(raw: object) -> datetime | None:
    if not isinstance(raw, str):
        return None
    try:
        value = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return value if value.tzinfo is not None else None


def _parse_float(raw: object) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    return float(raw) if math.isfinite(raw) else None


def window_bounds(
    windows: Sequence[dict[str, object]] | None,
) -> list[tuple[datetime, datetime]]:
    """Parsed ``(start, end)`` of the persisted run windows; bad rows are skipped."""
    out: list[tuple[datetime, datetime]] = []
    for item in windows or ():
        start = _parse_time(item.get("start"))
        end = _parse_time(item.get("end"))
        if start is not None and end is not None and end >= start:
            out.append((start, end))
    return out


def window_dates(
    windows: Sequence[dict[str, object]] | None, tz: tzinfo
) -> frozenset[date]:
    """Local dates covered by the run windows (start date through end date)."""
    dates: set[date] = set()
    for start, end in window_bounds(windows):
        day = start.astimezone(tz).date()
        last = end.astimezone(tz).date()
        while day <= last:
            dates.add(day)
            day += timedelta(days=1)
    return frozenset(dates)


def in_window(windows: Sequence[dict[str, object]] | None, when: datetime) -> bool:
    """Whether ``when`` lies inside a run window (start and end inclusive)."""
    return any(start <= when <= end for start, end in window_bounds(windows))


def learn_legionella_kwh(
    windows: Sequence[dict[str, object]] | None,
    quarter_kwh: Mapping[datetime, float | None],
    *,
    cycles: int,
    min_kwh: float,
    max_kwh: float,
) -> tuple[float, int] | None:
    """Median electric energy of the newest ``cycles`` complete run windows.

    ``quarter_kwh`` maps the UTC start of a quarter to the boiler energy of
    that quarter. A window counts only when every quarter from its start (floored
    to a quarter) up to its end is present and not ``None``; a partial window is
    ignored. The energy includes normal heating inside the window, so it is an
    upper estimate. Returns ``(clamped median, windows used)`` or ``None``.
    """
    step = timedelta(minutes=15)
    energies: list[float] = []
    for start, end in sorted(window_bounds(windows), key=lambda w: w[0]):
        first = datetime.fromtimestamp(
            start.timestamp() // step.total_seconds() * step.total_seconds(),
            start.tzinfo,
        )
        total, at, complete = 0.0, first, end > start
        while at < end and complete:
            value = quarter_kwh.get(at)
            if value is None or not math.isfinite(value) or value < 0:
                complete = False
            else:
                total += value
            at += step
        if complete:
            energies.append(total)
    energies = energies[-cycles:]
    if not energies:
        return None
    median = statistics.median(energies)
    return min(max(median, min_kwh), max_kwh), len(energies)


class LegionellaTracker:
    """Recognises the water heater's own legionella run from tank readings.

    A run opens when the temperature is above 60 C (``min_c``) and accumulates the time
    above 60 C between consecutive samples. It closes when readings stay at or
    below 60 C for longer than ``LEGIONELLA_CLOSE_GRACE`` (time below 60 C is
    not counted). It counts only with a peak of at least 61 C (``min_peak_c``;
    both thresholds default to these values and may be learned lower), some
    sample with power above zero and at least 30 min above 60 C. ``last_cycle``
    is the run start. Only the last cycle, its peak, the window list (each
    window with an optional ``planned_by_ems``, absent when unknown) and, when
    set, the thresholds persist; an open run is forgotten on restart. Nothing
    is written to a device.
    """

    def __init__(
        self, min_c: float | None = None, min_peak_c: float | None = None
    ) -> None:
        # Learned or configured run thresholds; ``None`` keeps the constants
        # (60 C to open a run, 61 C peak to count it).
        self.min_c: float | None = min_c
        self.min_peak_c: float | None = min_peak_c
        self.last_cycle: datetime | None = None
        self.peak_c: float | None = None
        self.windows: list[dict[str, object]] = []
        self._reset_run()

    def _reset_run(self) -> None:
        self._start: datetime | None = None
        self._end: datetime | None = None
        self._peak: float = 0.0
        self._above = timedelta(0)
        self._powered = False
        self._below_since: datetime | None = None
        self._last_seen: datetime | None = None
        self._planned: bool | None = None

    @property
    def run_min_c(self) -> float:
        return LEGIONELLA_MIN_C if self.min_c is None else self.min_c

    @property
    def run_min_peak_c(self) -> float:
        return LEGIONELLA_MIN_PEAK_C if self.min_peak_c is None else self.min_peak_c

    @property
    def run_open(self) -> bool:
        """Whether a run above 60 C is being tracked right now."""
        return self._start is not None

    @property
    def next_due(self) -> datetime | None:
        return next_cycle_due(self.last_cycle)

    def observe(
        self,
        now: datetime,
        temp_c: float | None,
        power_w: float | None = None,
        planned_by_ems: bool | None = None,
    ) -> bool:
        """Feed one sample; True when this sample closed a recognised run.

        ``planned_by_ems`` is read only on the sample that opens a run: whether
        the plan held a legionella heat-up then (``None`` when unknown). It is
        attribution by plan content, not proof of causation.
        """
        if temp_c is None or not math.isfinite(temp_c):
            return False
        if self._last_seen is not None and now - self._last_seen > LEGIONELLA_MAX_GAP:
            self._reset_run()  # sample gap: the run is unfinished
        self._last_seen = now
        if temp_c > self.run_min_c + _TOL:
            if self._start is None:
                self._start = now
                self._planned = planned_by_ems
            elif (
                self._below_since is None and self._end is not None and now > self._end
            ):
                self._above += now - self._end
            self._below_since = None
            self._end = now
            self._peak = max(self._peak, temp_c)
            if power_w is not None and power_w > 0:
                self._powered = True
            return False
        if self._start is None:
            self._reset_run()
            return False
        if self._below_since is None:
            self._below_since = now
        if now - self._below_since <= LEGIONELLA_CLOSE_GRACE:
            return False  # a short dip does not close the run
        recognised = (
            self._start is not None
            and self._end is not None
            and self._peak >= self.run_min_peak_c
            and self._powered
            and self._above >= LEGIONELLA_MIN_ABOVE
        )
        if recognised:
            self.last_cycle = self._start
            self.peak_c = self._peak
            window: dict[str, object] = {
                "start": self._start.isoformat(),
                "end": self._end.isoformat(),
                "peak_c": self._peak,
            }
            if self._planned is not None:
                window["planned_by_ems"] = self._planned
            self.windows.append(window)
            del self.windows[:-LEGIONELLA_MAX_WINDOWS]
        self._reset_run()
        return recognised

    def to_dict(self) -> dict[str, object]:
        out: dict[str, object] = {
            "last_cycle": self.last_cycle.isoformat() if self.last_cycle else None,
            "peak_c": self.peak_c,
            "windows": [dict(w) for w in self.windows],
        }
        if self.min_c is not None and self.min_peak_c is not None:
            out["min_c"] = self.min_c  # only when set: old state stays identical
            out["min_peak_c"] = self.min_peak_c
        return out

    @classmethod
    def from_dict(cls, raw: object) -> LegionellaTracker:
        """Restore from a stored section; garbage gives an empty tracker."""
        tracker = cls()
        if not isinstance(raw, dict):
            return tracker
        try:
            windows: list[dict[str, object]] = []
            for item in raw.get("windows") or []:
                start = _parse_time(item.get("start"))
                end = _parse_time(item.get("end"))
                peak = _parse_float(item.get("peak_c"))
                if start is None or end is None or peak is None or end < start:
                    continue
                window: dict[str, object] = {
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                    "peak_c": peak,
                }
                if item.get("source") == "stats":
                    window["source"] = "stats"
                if isinstance(item.get("planned_by_ems"), bool):
                    window["planned_by_ems"] = item["planned_by_ems"]
                windows.append(window)
            tracker.windows = windows[-LEGIONELLA_MAX_WINDOWS:]
            tracker.last_cycle = _parse_time(raw.get("last_cycle"))
            tracker.peak_c = _parse_float(raw.get("peak_c"))
            min_c = _parse_float(raw.get("min_c"))
            min_peak = _parse_float(raw.get("min_peak_c"))
            if min_c is not None and min_peak is not None and min_c <= min_peak:
                tracker.min_c, tracker.min_peak_c = min_c, min_peak
        except (AttributeError, TypeError):
            return cls()
        return tracker


def window_planned_by_ems(window: Mapping[str, object]) -> bool | None:
    """The stored attribution of one window: True, False or None (unknown)."""
    value = window.get("planned_by_ems")
    return value if isinstance(value, bool) else None
