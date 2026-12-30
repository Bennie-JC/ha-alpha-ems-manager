"""Learned EV charge sessions: pure records, run folding and bounded storage form.

No Home Assistant imports. A session is one closed charging run folded from the
registered EV energy (kWh per fixed interval). The record keeps only what a
multi-year pattern needs: start time, weekday, start hour, kWh, peak kW and a
season key. Optional fields add the plug-in and unplug time, the run end, the
available and charging minutes and the SoC at plug-in and unplug. ``None`` means
unknown and is never derived or defaulted. The list is bounded and pruning keeps
the newest sessions.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

from .connection import ConnectionWindow
from .plan_compare import PLAN_KEYS, START_PLAN_KEY, sanitize_plan

#: Most sessions kept (the newest by start time).
MAX_SESSIONS: Final = 1000
#: A run shorter than this adds nothing but noise.
MIN_SESSION_KWH: Final = 0.1
#: An interval at or above this energy rate (kW) counts as charging.
MIN_CHARGING_KW: Final = 0.5

_SEASONS: Final = (
    "winter",
    "winter",
    "spring",
    "spring",
    "spring",
    "summer",
    "summer",
    "summer",
    "autumn",
    "autumn",
    "autumn",
    "winter",
)


def season_key(moment: datetime) -> str:
    """Meteorological season of ``moment`` (winter is Dec to Feb)."""
    return _SEASONS[moment.month - 1]


@dataclass(frozen=True)
class ChargeSession:
    """One closed charging run."""

    start: datetime
    weekday: int
    start_hour: int
    kwh: float
    peak_kw: float
    season: str
    plug_in: datetime | None = None
    unplug: datetime | None = None
    run_end: datetime | None = None
    #: Minutes from plug-in to unplug.
    available_min: float | None = None
    #: Minutes actually charging inside the window.
    charging_min: float | None = None
    soc_plug_in: float | None = None
    soc_unplug: float | None = None
    #: Measured power profile (kW) of the run and the minutes from its first
    #: power sample until the car's SoC reached 90 %; ``None`` when unknown.
    power_avg_kw: float | None = None
    power_p10_kw: float | None = None
    power_max_kw: float | None = None
    minutes_to_90pct: float | None = None
    #: kWh of each consecutive interval of the run, starting at ``start``;
    #: ``None`` for legacy sessions or runs longer than ``MAX_QUARTER_KWH``.
    quarter_kwh: tuple[float, ...] | None = None
    #: Snapshot of the planned values (see ``plan_compare.PLAN_KEYS``) kept
    #: through re-folds and merges; ``None`` when no plan was captured.
    plan: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        out = self._base_dict()
        for key in ("plug_in", "unplug", "run_end"):
            moment = getattr(self, key)
            if moment is not None:
                out[key] = moment.isoformat()
        for key in ("available_min", "charging_min"):
            value = getattr(self, key)
            if value is not None:
                out[key] = round(value, 1)
        for key in ("soc_plug_in", "soc_unplug", "minutes_to_90pct"):
            value = getattr(self, key)
            if value is not None:
                out[key] = round(value, 1)
        for key in ("power_avg_kw", "power_p10_kw", "power_max_kw"):
            value = getattr(self, key)
            if value is not None:
                out[key] = round(value, 3)
        if self.quarter_kwh:
            out["quarter_kwh"] = [round(k, 4) for k in self.quarter_kwh]
        if self.plan:
            out["plan"] = {
                k: self.plan[k] for k in (*PLAN_KEYS, START_PLAN_KEY) if k in self.plan
            }
        return out

    def _base_dict(self) -> dict[str, Any]:
        return {
            "start": self.start.isoformat(),
            "weekday": self.weekday,
            "start_hour": self.start_hour,
            "kwh": round(self.kwh, 3),
            "peak_kw": round(self.peak_kw, 3),
            "season": self.season,
        }


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def _soc(value: Any) -> float | None:
    number = _finite(value)
    return number if number is not None and number <= 100 else None


def _moment(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


#: Longest run (in intervals) whose per-interval energy is stored.
MAX_QUARTER_KWH: Final = 96


def _quarter_kwh(value: Any) -> tuple[float, ...] | None:
    """A stored per-interval kWh list; ``None`` unless every entry is valid."""
    if not isinstance(value, (list, tuple)) or not 0 < len(value) <= MAX_QUARTER_KWH:
        return None
    out = [_finite(v) for v in value]
    return None if any(v is None for v in out) else tuple(out)  # type: ignore[arg-type]


def _window(raw: Mapping[str, Any]) -> dict[str, Any]:
    """The optional window fields of a stored dict; unknown stays ``None``."""
    plug_in = _moment(raw.get("plug_in"))
    unplug = _moment(raw.get("unplug"))
    available = _finite(raw.get("available_min"))
    if plug_in is not None and unplug is not None:
        try:
            if unplug < plug_in:
                plug_in = unplug = available = None
        except TypeError:  # naive against aware
            plug_in = unplug = available = None
    else:
        available = None
    return {
        "plug_in": plug_in,
        "unplug": unplug,
        "run_end": _moment(raw.get("run_end")),
        "available_min": available,
        "charging_min": _finite(raw.get("charging_min")),
        "soc_plug_in": _soc(raw.get("soc_plug_in")),
        "soc_unplug": _soc(raw.get("soc_unplug")),
        "power_avg_kw": _finite(raw.get("power_avg_kw")),
        "power_p10_kw": _finite(raw.get("power_p10_kw")),
        "power_max_kw": _finite(raw.get("power_max_kw")),
        "minutes_to_90pct": _finite(raw.get("minutes_to_90pct")),
        "quarter_kwh": _quarter_kwh(raw.get("quarter_kwh")),
        "plan": sanitize_plan(raw.get("plan")),
    }


def session_from_dict(raw: Any) -> ChargeSession | None:
    """A session from a stored dict, or None when unusable.

    Older payloads may lack ``weekday``, ``start_hour``, ``peak_kw`` or
    ``season``: they are derived from ``start`` (peak falls back to 0). The
    plug-in, unplug, run end, minute and SoC fields are never derived: when
    absent or invalid they are ``None``.
    """
    if not isinstance(raw, Mapping):
        return None
    try:
        start = datetime.fromisoformat(str(raw["start"]))
    except (KeyError, ValueError):
        return None
    kwh = _finite(raw.get("kwh"))
    if kwh is None:
        return None
    weekday = raw.get("weekday")
    if (
        not isinstance(weekday, int)
        or isinstance(weekday, bool)
        or not 0 <= weekday <= 6
    ):
        weekday = start.weekday()
    hour = raw.get("start_hour")
    if not isinstance(hour, int) or isinstance(hour, bool) or not 0 <= hour <= 23:
        hour = start.hour
    season = raw.get("season")
    if not isinstance(season, str) or not season:
        season = season_key(start)
    return ChargeSession(
        start,
        weekday,
        hour,
        kwh,
        _finite(raw.get("peak_kw")) or 0.0,
        season,
        **_window(raw),
    )


def prune_sessions(
    sessions: Iterable[ChargeSession], limit: int = MAX_SESSIONS
) -> list[ChargeSession]:
    """Distinct sessions (by start), oldest first, keeping the newest ``limit``."""
    by_start: dict[str, ChargeSession] = {}
    for item in sessions:
        by_start[item.start.isoformat()] = item
    ordered = sorted(by_start.values(), key=lambda s: s.start)
    return ordered[-limit:] if limit > 0 else []


def _run_quarter_kwh(
    run: Sequence[tuple[datetime, float]], interval: timedelta
) -> tuple[float, ...] | None:
    """kWh per consecutive interval from the run start (a gap is 0 kWh)."""
    if not run or interval.total_seconds() <= 0:
        return None
    first = run[0][0]
    slots: dict[int, float] = {}
    for moment, kwh in run:
        slots[round((moment - first) / interval)] = kwh
    count = max(slots) + 1
    if count > MAX_QUARTER_KWH:
        return None
    return tuple(slots.get(i, 0.0) for i in range(count))


def fold_sessions(
    samples: Sequence[tuple[datetime, float]],
    interval: timedelta,
    *,
    min_kw: float = MIN_CHARGING_KW,
    min_kwh: float = MIN_SESSION_KWH,
    include_open: bool = False,
) -> list[ChargeSession]:
    """Fold ``(interval start, kWh in that interval)`` samples into sessions.

    A run is consecutive samples (no gap longer than ``interval``) whose rate
    is at least ``min_kw``. The run still open at the last sample is not
    closed (unless ``include_open``, a read-only view of the running charge),
    so it is returned by a later call once more data arrived. The run
    end is the last sample start plus ``interval``; the charging minutes are the
    sample count times the interval.
    """
    hours = interval.total_seconds() / 3600.0
    if hours <= 0:
        return []
    ordered = sorted(samples, key=lambda s: s[0])
    out: list[ChargeSession] = []
    run: list[tuple[datetime, float]] = []

    def close() -> None:
        total = sum(k for _, k in run)
        if run and total >= min_kwh:
            start = run[0][0]
            out.append(
                ChargeSession(
                    start,
                    start.weekday(),
                    start.hour,
                    total,
                    max(k for _, k in run) / hours,
                    season_key(start),
                    run_end=run[-1][0] + interval,
                    charging_min=len(run) * interval.total_seconds() / 60.0,
                    quarter_kwh=_run_quarter_kwh(run, interval),
                )
            )
        run.clear()

    for moment, kwh in ordered:
        value = _finite(kwh)
        charging = value is not None and value / hours >= min_kw
        if run and moment - run[-1][0] > interval:
            close()
        if charging and value is not None:
            run.append((moment, value))
        else:
            close()
    # The trailing run may still be charging: leave it open.
    if run and ordered and ordered[-1][0] == run[-1][0] and not include_open:
        run.clear()
    else:
        close()
    return out


#: SoC (percent) the ``minutes_to_90pct`` figure waits for.
SOC_TARGET_PCT: Final = 90.0


def power_profile(samples: Sequence[tuple[datetime, float]]) -> dict[str, float | None]:
    """Average, 10th-percentile and maximum of ``(time, kW)`` samples.

    Pure. Samples that are not finite or negative are ignored; without any the
    three figures are ``None``. The percentile interpolates linearly.
    """
    values = sorted(v for v in (_finite(kw) for _, kw in samples) if v is not None)
    if not values:
        return {"power_avg_kw": None, "power_p10_kw": None, "power_max_kw": None}
    pos = 0.1 * (len(values) - 1)
    low = int(pos)
    high = min(low + 1, len(values) - 1)
    p10 = values[low] + (values[high] - values[low]) * (pos - low)
    return {
        "power_avg_kw": sum(values) / len(values),
        "power_p10_kw": p10,
        "power_max_kw": values[-1],
    }


def minutes_to_soc(
    samples: Sequence[tuple[datetime, float]],
    soc_points: Iterable[tuple[datetime, float]],
    target: float = SOC_TARGET_PCT,
) -> float | None:
    """Minutes from the first power sample until the SoC reached ``target``.

    Only SoC points from the first power sample on count. The figure is set
    only when a point below ``target`` is followed by one at or above it; a car
    that already started at or above ``target`` never crossed it, so ``None``.
    """
    if not samples:
        return None
    first = min(when for when, _ in samples)
    below = False
    for when, soc in sorted(soc_points, key=lambda p: p[0]):
        if when < first or _soc(soc) is None:
            continue
        if soc < target:
            below = True
        elif below:
            return _minutes(when - first)
    return None


def _minutes(delta: timedelta) -> float:
    return delta.total_seconds() / 60.0


def attach_plan_snapshots(
    sessions: Sequence[ChargeSession], snapshots: Mapping[str, Mapping[str, Any]]
) -> tuple[list[ChargeSession], dict[str, Mapping[str, Any]]]:
    """Give each plan-less session the snapshot keyed by its ISO ``plug_in``.

    Returns ``(sessions, remaining)``. A matching key is consumed, also when
    the session already carries a plan (that plan is left untouched).
    """
    remaining = dict(snapshots)
    out: list[ChargeSession] = []
    for item in sessions:
        key = item.plug_in.isoformat() if item.plug_in is not None else None
        if key is not None and key in remaining:
            plan = remaining.pop(key)
            if item.plan is None:
                item = replace(item, plan=dict(plan))
        out.append(item)
    return out, remaining


def attach_windows(
    sessions: Sequence[ChargeSession],
    windows: Iterable[ConnectionWindow],
    soc_points: Iterable[tuple[datetime, float]] = (),
    open_window: ConnectionWindow | None = None,
) -> list[ChargeSession]:
    """Sessions with the connection window that contains their start.

    A window matches when ``plug_in <= start <= unplug`` (edges inclusive); a
    window with unknown ``plug_in`` never matches. The open window matches when
    its ``plug_in`` is known and ``start >= plug_in``; it sets only ``plug_in``.
    A closed incomplete window sets ``plug_in`` and ``unplug`` but leaves
    ``available_min`` unknown. A run without a window keeps every window field
    ``None``.

    ``charging_min`` stays the recorded value, clipped to ``start`` .. ``unplug``
    (an upper bound when the run has gaps); it is ``None`` when the run has no
    recorded ``run_end`` or ``charging_min`` or when the window is unknown.

    ``soc_points`` are ``(time, soc)`` pairs the caller already filtered for a
    healthy, fresh car SoC. SoC at plug-in is the first point inside the window,
    at unplug the last; ``None`` when there is none. Returns new sessions.
    """
    closed = [w for w in windows if w.plug_in is not None]
    points = sorted(soc_points, key=lambda p: p[0])
    out: list[ChargeSession] = []
    for item in sessions:
        out.append(_attach_one(item, closed, points, open_window))
    return out


def _attach_one(
    item: ChargeSession,
    closed: Sequence[ConnectionWindow],
    points: Sequence[tuple[datetime, float]],
    open_window: ConnectionWindow | None,
) -> ChargeSession:
    match: ConnectionWindow | None = None
    for window in closed:
        if (
            window.plug_in is not None
            and window.unplug is not None
            and window.plug_in <= item.start <= window.unplug
        ):
            match = window
            break
    if (
        match is None
        and open_window is not None
        and open_window.plug_in is not None
        and item.start >= open_window.plug_in
    ):
        match = open_window
    if match is None or match.plug_in is None:
        return item
    plug_in, unplug = match.plug_in, match.unplug
    available: float | None = None
    charging = item.charging_min
    if unplug is not None:
        if not match.incomplete:
            available = _minutes(unplug - plug_in)
        if item.run_end is None or charging is None:
            charging = None
        else:
            charging = min(charging, _minutes(unplug - item.start))
    elif item.run_end is None:
        charging = None
    inside = [
        soc
        for when, soc in points
        if plug_in <= when and (unplug is None or when <= unplug)
    ]
    return replace(
        item,
        plug_in=plug_in,
        unplug=unplug,
        available_min=available,
        charging_min=charging,
        soc_plug_in=inside[0] if inside else None,
        soc_unplug=inside[-1] if inside and unplug is not None else None,
    )


def merge_sessions(
    stored: Iterable[ChargeSession], new: Iterable[ChargeSession]
) -> list[ChargeSession]:
    """Merge ``new`` into ``stored`` by start, then prune to the bound.

    A session with a known window (``available_min``) replaces one with an
    unknown window; an unknown window never overwrites a known one. Otherwise
    the newer (``new``) session wins. A stored ``plan`` always survives.
    """
    by_start: dict[str, ChargeSession] = {}
    for item in stored:
        by_start[item.start.isoformat()] = item
    for item in new:
        key = item.start.isoformat()
        old = by_start.get(key)
        if (
            old is not None
            and old.available_min is not None
            and item.available_min is None
        ):
            continue
        if old is not None and old.plan is not None and item.plan != old.plan:
            # A stored plan is never wiped or replaced by a re-fold.
            item = replace(item, plan=old.plan)
        by_start[key] = item
    return prune_sessions(by_start.values())


def sessions_to_payload(
    sessions: Iterable[ChargeSession],
    tracker: dict[str, Any] | None = None,
    plan_snapshots: Mapping[str, Mapping[str, Any]] | None = None,
    registered_kwh: Mapping[date, float] | None = None,
    saved_at: datetime | None = None,
    open_run: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {"sessions": [s.to_dict() for s in prune_sessions(sessions)]}
    if open_run:
        out["open_run"] = dict(open_run)
    if registered_kwh and saved_at is not None:
        out["registered_kwh"] = {d.isoformat(): v for d, v in registered_kwh.items()}
        out["registered_kwh_saved_at"] = saved_at.isoformat()
    if tracker is not None:
        out["tracker"] = tracker
    if plan_snapshots:
        out["plan_snapshots"] = {k: dict(v) for k, v in plan_snapshots.items()}
    return out


def open_run_to_payload(
    samples: Sequence[tuple[datetime, float]],
    power_points: Sequence[tuple[datetime, float]],
    folded_until: datetime | None,
) -> dict[str, Any] | None:
    """The open session build-up as plain data (UTC ISO times); ``None`` if empty."""
    if not samples and not power_points:
        return None
    out: dict[str, Any] = {
        "samples": [
            [m.astimezone(UTC).isoformat(), k]
            for m, k in samples
            if _finite(k) is not None
        ],
        "power_points": [
            [m.astimezone(UTC).isoformat(), k]
            for m, k in power_points
            if _finite(k) is not None
        ],
    }
    if folded_until is not None:
        out["folded_until"] = folded_until.astimezone(UTC).isoformat()
    return out


def _timed_values(raw: Any) -> list[tuple[datetime, float]]:
    out: list[tuple[datetime, float]] = []
    if not isinstance(raw, (list, tuple)):
        return out
    for item in raw:
        try:
            moment = _moment(item[0])
            value = _finite(item[1])
        except (TypeError, IndexError, KeyError):
            continue
        if moment is not None and moment.tzinfo is not None and value is not None:
            out.append((moment, value))
    return out


def open_run_from_payload(
    raw: Any, sample_limit: int, point_limit: int
) -> tuple[list[tuple[datetime, float]], list[tuple[datetime, float]], datetime | None]:
    """``(samples, power points, folded_until)``; empty when absent or corrupt.

    Samples and points older than ``folded_until`` are dropped (they already
    belong to a recorded session), duplicate sample starts keep the last one,
    and both lists are capped to the newest ``*_limit`` entries. Never raises.
    """
    try:
        block = raw.get("open_run") if isinstance(raw, Mapping) else None
        if not isinstance(block, Mapping):
            return [], [], None
        folded = _moment(block.get("folded_until"))
        if folded is not None and folded.tzinfo is None:
            folded = None
        samples = dict(_timed_values(block.get("samples")))
        points = _timed_values(block.get("power_points"))
        if folded is not None:
            samples = {m: k for m, k in samples.items() if m >= folded}
            points = [p for p in points if p[0] >= folded]
        ordered = sorted(samples.items())
        return (
            ordered[-sample_limit:] if sample_limit > 0 else [],
            sorted(points)[-point_limit:] if point_limit > 0 else [],
            folded,
        )
    except Exception:
        return [], [], None


def plan_snapshots_from_payload(raw: Any) -> dict[str, dict[str, Any]]:
    """Stored plan snapshots keyed by ISO ``plug_in``; empty when absent."""
    items = raw.get("plan_snapshots") if isinstance(raw, Mapping) else None
    if not isinstance(items, Mapping):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for key, value in items.items():
        plan = sanitize_plan(value)
        if isinstance(key, str) and plan is not None:
            out[key] = plan
    return out


#: A stored per-day EV energy older than this is not restored (partial day).
EV_REGISTERED_RESTORE_MAX_GAP_S: Final = 900.0


def registered_kwh_from_payload(
    raw: Any, now: datetime, today: date
) -> dict[date, float]:
    """Stored per-day integrated EV kWh for today and yesterday; never raises.

    Empty when the key is absent, the save is older than
    ``EV_REGISTERED_RESTORE_MAX_GAP_S`` (or in the future), or the value is
    malformed. Negative, non-finite or badly keyed entries are dropped.
    """
    try:
        if not isinstance(raw, Mapping):
            return {}
        items = raw.get("registered_kwh")
        saved = raw.get("registered_kwh_saved_at")
        if not isinstance(items, Mapping) or not isinstance(saved, str):
            return {}
        saved_at = datetime.fromisoformat(saved)
        if saved_at.tzinfo is None or now.tzinfo is None:
            return {}
        gap = (now - saved_at).total_seconds()
        if gap < 0 or gap > EV_REGISTERED_RESTORE_MAX_GAP_S:
            return {}
        out: dict[date, float] = {}
        for key, value in items.items():
            try:
                day = date.fromisoformat(key)
            except (TypeError, ValueError):
                continue
            if day < today - timedelta(days=1) or day > today:
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            if math.isfinite(value) and value >= 0:
                out[day] = float(value)
        return out
    except Exception:
        return {}


def sessions_tracker_from_payload(raw: Any) -> dict[str, Any] | None:
    """The stored connection tracker snapshot, or ``None`` when absent."""
    if not isinstance(raw, Mapping):
        return None
    snapshot = raw.get("tracker")
    return dict(snapshot) if isinstance(snapshot, Mapping) else None


def sessions_from_payload(raw: Any) -> list[ChargeSession]:
    """Sessions of a stored payload: a dict with ``sessions`` or a bare list."""
    items = raw.get("sessions") if isinstance(raw, Mapping) else raw
    if not isinstance(items, (list, tuple)):
        return []
    return prune_sessions(s for s in map(session_from_dict, items) if s is not None)
