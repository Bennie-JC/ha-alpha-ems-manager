"""Shadow tracker for short battery discharge peaks while the battery is held.

Record-only and pure: no Home Assistant state, no I/O, no writes, and no
import of any service or register code. It sits next to ``MidPeakTracker``
(``mid_peak_shadow.py``), which keeps its plan-ceiling threshold. This tracker
uses a fixed low threshold (default 2 kW) so the short peaks of a financial
hold just above the reserve are seen.

The caller decides ``hold_active`` and passes the SoC-reserve margin in
percentage points; this module defines neither. Sign convention as in the
rest of the code: the battery value is canonical (negative is charge), grid
export is >= 0. A peak shorter than the sampling cadence can go unseen.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

KIND_HOLD = "hold"
FLAG_HOLD_PEAK = "hold_discharge_peak"

THRESHOLD_W = 2000.0
WINDOW_S = 30.0
QUIET_S = 10.0
PV_ACTIVE_W = 50.0
MAX_HOUR_ENTRIES = 48
MAX_DAY_ENTRIES = 14
#: A gap longer than this between two aggregator steps is not counted as hold time.
MAX_STEP_GAP_S = 120.0

BUCKET_LT_1_0 = "lt_1_0"
BUCKET_MID = "mid"
BUCKET_GE_1_2 = "ge_1_2"
BUCKET_UNKNOWN = "unknown"
BUCKETS = (BUCKET_LT_1_0, BUCKET_MID, BUCKET_GE_1_2, BUCKET_UNKNOWN)


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if value == value and abs(value) != float("inf") else None


def margin_bucket(margin_pp: Any) -> str:
    """Bucket of the SoC-reserve margin; ``unknown`` when it is missing."""
    margin = _num(margin_pp)
    if margin is None:
        return BUCKET_UNKNOWN
    if margin < 1.0:
        return BUCKET_LT_1_0
    if margin >= 1.2:
        return BUCKET_GE_1_2
    return BUCKET_MID


@dataclass
class _Open:
    t0: datetime
    rec: dict[str, Any]
    last: tuple[float, float, float] | None = None  # (t_s, battery_w, export_w)
    quiet_since: float | None = None
    discharging: bool = True


class HoldPeakTracker:
    """Track at most one open hold-peak record; pure, no I/O."""

    def __init__(
        self,
        *,
        threshold_w: float = THRESHOLD_W,
        window_s: float = WINDOW_S,
        quiet_s: float = QUIET_S,
    ) -> None:
        self.threshold_w = float(threshold_w)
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
        pv_w: float | None,
        margin_pp: float | None,
        hold_active: bool,
    ) -> list[tuple[str, dict[str, Any]]]:
        """Advance by one sample; return ``("open"|"close", record)`` events.

        ``hold_active`` only gates opening: an open record keeps running.
        """
        events: list[tuple[str, dict[str, Any]]] = []
        cur = self._open
        discharge = _num(battery_discharge_w)
        export = _num(export_w)
        if cur is None:
            if not hold_active or discharge is None or discharge <= self.threshold_w:
                return events
            margin = _num(margin_pp)
            rec = {
                "kind": KIND_HOLD,
                "started_at": now.isoformat(),
                "window_s": self.window_s,
                "threshold_w": self.threshold_w,
                "max_battery_discharge_w": discharge,
                "soc_reserve_margin_pp": margin,
                "margin_bucket": margin_bucket(margin),
                "pv_w": _num(pv_w),
                "discharge_wh": 0.0,
                "charged_back_wh": 0.0,
                "export_wh": 0.0,
                "charge_pulses": 0,
                "samples": 0,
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
            dt_h = (end_s - cur.last[0]) / 3600.0
            if cur.last[1] > 0:
                rec["discharge_wh"] += cur.last[1] * dt_h
            elif cur.last[1] < 0:
                rec["charged_back_wh"] += -cur.last[1] * dt_h
            rec["export_wh"] += cur.last[2] * dt_h
            cur.last = (end_s, cur.last[1], cur.last[2])
        if t_s >= self.window_s:
            events.append(("close", self._finish(rec, cur, t_s)))
            self._open = None
            return events
        if discharge is None:
            cur.last = None
            return events
        rec["samples"] += 1
        rec["max_battery_discharge_w"] = max(rec["max_battery_discharge_w"], discharge)
        cur.last = (t_s, discharge, max(0.0, export) if export is not None else 0.0)
        if discharge < 0 and cur.discharging:
            rec["charge_pulses"] += 1
        cur.discharging = discharge >= 0
        if discharge > self.threshold_w:
            cur.quiet_since = None
        else:
            if cur.quiet_since is None:
                cur.quiet_since = t_s
            if t_s - cur.quiet_since >= self.quiet_s:
                events.append(("close", self._finish(rec, cur, t_s)))
                self._open = None
        return events

    def _finish(self, rec: dict[str, Any], cur: _Open, t_s: float) -> dict[str, Any]:
        out = dict(rec)
        # The peak lasts until the discharge first fell to the threshold.
        end = cur.quiet_since if cur.quiet_since is not None else t_s
        out["duration_s"] = round(min(end, self.window_s), 1)
        out["max_battery_discharge_w"] = round(out["max_battery_discharge_w"], 1)
        for key in ("discharge_wh", "charged_back_wh", "export_wh"):
            out[key] = round(out[key], 4)
        out["flag"] = FLAG_HOLD_PEAK
        return out


def _blank() -> dict[str, float]:
    return {
        "hold_seconds_pv_gt_50w": 0.0,
        "peak_count": 0,
        "gross_discharge_kwh": 0.0,
        "net_export_kwh": 0.0,
    }


def _blank_entry() -> dict[str, Any]:
    entry: dict[str, Any] = _blank()
    entry["by_bucket"] = {b: _blank() for b in BUCKETS}
    return entry


class HoldPeakAggregator:
    """Per local hour and per local day counters, in total and per bucket."""

    def __init__(self) -> None:
        self.hours: dict[str, dict[str, Any]] = {}
        self.days: dict[str, dict[str, Any]] = {}
        self._prev: datetime | None = None

    def reset(self) -> None:
        self._prev = None

    def _entries(self, when: datetime) -> list[dict[str, Any]]:
        hour_key = when.strftime("%Y-%m-%dT%H")
        day_key = when.strftime("%Y-%m-%d")
        out = []
        for store, key, cap in (
            (self.hours, hour_key, MAX_HOUR_ENTRIES),
            (self.days, day_key, MAX_DAY_ENTRIES),
        ):
            if key not in store:
                store[key] = _blank_entry()
                for old in sorted(store)[:-cap]:
                    del store[old]
            out.append(store.get(key))
        return [e for e in out if e is not None]

    def step(
        self,
        now: datetime,
        hold_active: bool,
        pv_w: float | None,
        margin_pp: float | None = None,
    ) -> None:
        """Add the seconds since the previous step while hold is on and PV > 50 W."""
        prev, self._prev = self._prev, now
        pv = _num(pv_w)
        if prev is None or not hold_active or pv is None or pv <= PV_ACTIVE_W:
            return
        elapsed = (now - prev).total_seconds()
        if not 0 < elapsed <= MAX_STEP_GAP_S:
            return
        bucket = margin_bucket(margin_pp)
        for entry in self._entries(now):
            entry["hold_seconds_pv_gt_50w"] += elapsed
            entry["by_bucket"][bucket]["hold_seconds_pv_gt_50w"] += elapsed

    def add_peak(self, record: dict[str, Any]) -> None:
        """Add a closed ``HoldPeakTracker`` record to its hour and day."""
        try:
            when = datetime.fromisoformat(record["started_at"])
        except (KeyError, TypeError, ValueError):
            return
        bucket = record.get("margin_bucket")
        if bucket not in BUCKETS:
            bucket = BUCKET_UNKNOWN
        gross = (_num(record.get("discharge_wh")) or 0.0) / 1000.0
        net = (_num(record.get("export_wh")) or 0.0) / 1000.0
        for entry in self._entries(when):
            for part in (entry, entry["by_bucket"][bucket]):
                part["peak_count"] += 1
                part["gross_discharge_kwh"] += gross
                part["net_export_kwh"] += net
