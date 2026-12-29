"""Shadow detector for battery discharge peaks outside any dispatch window.

Observe-only (option ``execution_post_stop_peak_shadow``, default off). The
tracker watches one sample per call and opens a record when the battery
discharge exceeds the plan ceiling while the caller says no stop or start
record owns the peak. It closes after ``quiet_s`` seconds at or below the
ceiling, or at ``window_s``. It reads no Home Assistant state and writes
nothing, so it is unit-testable with synthetic series.

A peak shorter than the sampling cadence can still go unseen.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

KIND_MID = "mid"
FLAG_MID_SPIKE = "mid_discharge_spike"
LAST_WRITE_NONE = "none"
LAST_WRITE_KINDS = (
    "reserve_raise",
    "reserve_lower",
    "dispatch_start",
    "dispatch_stop",
    "helper",
)

#: ``(when, kind)`` of the latest own write, or ``None``.
LastWrite = tuple[datetime, str] | None


@dataclass
class _Open:
    t0: datetime
    rec: dict[str, Any]
    last: tuple[float, float] | None = None  # (t_s, export_w) for sample-and-hold
    quiet_since: float | None = None


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if value == value and abs(value) != float("inf") else None


MARGIN_BINS = ("lt1", "1to5", "ge5")
#: Largest gap (s) between two sampler ticks that still counts as time.
MARGIN_MAX_GAP_S = 5.0


def margin_pct(soc: Any, reserve: Any) -> float | None:
    """Return SoC minus reserve in percentage points, or ``None`` if unknown."""
    soc_v, reserve_v = _num(soc), _num(reserve)
    if soc_v is None or reserve_v is None:
        return None
    return round(soc_v - reserve_v, 2)


def margin_bin(margin: Any) -> str | None:
    """Return the bin key for a margin in pp (``lt1``, ``1to5``, ``ge5``)."""
    value = _num(margin)
    if value is None:
        return None
    if value < 1:
        return "lt1"
    return "1to5" if value < 5 else "ge5"


class MarginTally:
    """Fixed-size per-local-day tally of sampler seconds and peaks per bin."""

    def __init__(self) -> None:
        self.day: str | None = None
        self._last: datetime | None = None
        self._bins: dict[str, dict[str, float | int]] = {}
        self._clear()

    def _clear(self) -> None:
        self._bins = {k: {"seconds": 0.0, "peaks": 0} for k in MARGIN_BINS}

    def _roll(self, day: str) -> None:
        if self.day != day:
            self.day = day
            self._clear()
            self._last = None

    def tick(self, now: datetime, day: str, margin: Any) -> None:
        """Add the time since the previous tick to the bin of ``margin``."""
        self._roll(day)
        last, self._last = self._last, now
        key = margin_bin(margin)
        if last is None or key is None:
            return
        gap = (now - last).total_seconds()
        if 0 < gap <= MARGIN_MAX_GAP_S:
            self._bins[key]["seconds"] += gap

    def pause(self) -> None:
        """Forget the previous tick (own dispatch active, sampler off)."""
        self._last = None

    def peak(self, day: str, margin: Any) -> None:
        """Count one opened peak record in the bin of ``margin``."""
        self._roll(day)
        key = margin_bin(margin)
        if key is not None:
            self._bins[key]["peaks"] += 1

    def snapshot(self, day: str) -> dict[str, dict[str, float | int]]:
        """Return the bins for ``day`` (all zero for another day)."""
        src = self._bins if self.day == day else None
        return {
            k: {
                "seconds": round(float(src[k]["seconds"]), 1) if src else 0.0,
                "peaks": int(src[k]["peaks"]) if src else 0,
            }
            for k in MARGIN_BINS
        }


class MidPeakTracker:
    """Track at most one open ``mid`` record; pure, no I/O."""

    def __init__(self, *, window_s: float = 30.0, quiet_s: float = 10.0) -> None:
        self.window_s = float(window_s)
        self.quiet_s = float(quiet_s)
        self._open: _Open | None = None

    @property
    def is_open(self) -> bool:
        return self._open is not None

    def reset(self) -> None:
        """Drop an open record without emitting it."""
        self._open = None

    def step(
        self,
        now: datetime,
        battery_discharge_w: float | None,
        export_w: float | None,
        import_w: float | None,
        soc: float | None,
        reserve_pct: float | None,
        ceiling_w: float | None,
        last_write: LastWrite,
        *,
        blocked: bool = False,
    ) -> list[tuple[str, dict[str, Any]]]:
        """Advance by one sample; return ``("open"|"close", record)`` events.

        ``blocked`` is true while another record (stop or start) owns the peak:
        no new record opens then. An open record keeps running.
        """
        events: list[tuple[str, dict[str, Any]]] = []
        cur = self._open
        discharge = _num(battery_discharge_w)
        export = _num(export_w)
        ceiling = _num(ceiling_w)
        if cur is None:
            if (
                blocked
                or discharge is None
                or ceiling is None
                or ceiling <= 0
                or discharge <= ceiling
            ):
                return events
            since, kind = None, LAST_WRITE_NONE
            if last_write is not None:
                since = max(0.0, round((now - last_write[0]).total_seconds(), 1))
                kind = last_write[1]
            soc_v = _num(soc)
            rec = {
                "kind": KIND_MID,
                "started_at": now.isoformat(),
                "window_s": self.window_s,
                "max_battery_discharge_w": discharge,
                "max_grid_export_w": 0.0,
                "export_wh": 0.0,
                "samples": 0,
                "seconds_since_last_own_write": since,
                "last_own_write_kind": kind,
                "soc_before": soc_v,
                "soc_after": soc_v,
                "soc_crossed_reserve": False,
                "reserve_readback_pct": _num(reserve_pct),
                "margin_pct": margin_pct(soc_v, reserve_pct),
                "reserve_pct": _num(reserve_pct),
                "ceiling_w": ceiling,
                "sign_convention": {
                    "battery": "negative_is_charge",
                    "grid": "positive_is_import",
                },
            }
            cur = self._open = _Open(t0=now, rec=rec)
            events.append(("open", rec))
        rec = cur.rec
        t_s = (now - cur.t0).total_seconds()
        end_s = min(t_s, self.window_s)
        if cur.last is not None and end_s > cur.last[0]:
            rec["export_wh"] += cur.last[1] * (end_s - cur.last[0]) / 3600.0
            cur.last = (end_s, cur.last[1])
        if t_s >= self.window_s:
            events.append(("close", self._finish(rec, t_s)))
            self._open = None
            return events
        if discharge is None or export is None:
            cur.last = None
            return events
        rec["samples"] += 1
        rec["max_battery_discharge_w"] = max(rec["max_battery_discharge_w"], discharge)
        rec["max_grid_export_w"] = max(rec["max_grid_export_w"], export)
        soc_v = _num(soc)
        if soc_v is not None:
            if rec["soc_before"] is None:
                rec["soc_before"] = soc_v
            rec["soc_after"] = soc_v
        cur.last = (t_s, max(0.0, export))
        if ceiling is not None and discharge > ceiling:
            cur.quiet_since = None
        else:
            if cur.quiet_since is None:
                cur.quiet_since = t_s
            if t_s - cur.quiet_since >= self.quiet_s:
                events.append(("close", self._finish(rec, t_s)))
                self._open = None
        return events

    def _finish(self, rec: dict[str, Any], t_s: float) -> dict[str, Any]:
        out = dict(rec)
        out["duration_s"] = round(min(t_s, self.window_s), 1)
        for key in ("max_battery_discharge_w", "max_grid_export_w"):
            out[key] = round(out[key], 1)
        out["export_wh"] = round(out["export_wh"], 2)
        before, after = out["soc_before"], out["soc_after"]
        reserve = out["reserve_readback_pct"]
        out["soc_crossed_reserve"] = (
            before is not None
            and after is not None
            and reserve is not None
            and before != after
            and min(before, after) <= reserve <= max(before, after)
        )
        out["flag"] = FLAG_MID_SPIKE
        return out
