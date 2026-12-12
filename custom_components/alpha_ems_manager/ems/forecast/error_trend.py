"""Rolling forecast-error trend per quantity and forecaster (pure Python).

Every completed forecast/actual comparison is handed in as the result of
``score.score()`` (nothing is recomputed here). Scores are aggregated per day
and per ISO week so the improvement over 24 h, 7 d, 30 d and the weekly trend
can be shown. The state is JSON-safe and bounded: at most ``MAX_WEEKS`` weeks
and ``MAX_DAYS`` days per (quantity, forecaster), at most ``MAX_FORECASTERS``
forecasters per quantity.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from typing import Any

from .score import ForecastScore

QUANTITIES = ("load", "pv", "cop")
MAX_WEEKS = 12
MAX_DAYS = 35
MAX_FORECASTERS = 8

LOAD_CHAMPION_ID = "load_champion"
LOAD_CHALLENGER_ID = "load_challenger"
PV_CORRECTION_ID = "pv_correction"

# Bucket layout: [samples, sum of abs error, bias_pct * samples, samples with bias]
_N, _ABS, _BIAS, _BN = range(4)


def _finite(value: Any) -> float | None:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _week_key(day: date) -> str:
    iso = day.isocalendar()
    return f"{iso.year:04d}-W{iso.week:02d}"


def _week_start(key: str) -> date:
    year, week = key.split("-W")
    return date.fromisocalendar(int(year), int(week), 1)


def _merge(target: list[float], other: list[float]) -> None:
    for i in range(4):
        target[i] += other[i]


def _view(bucket: list[float]) -> dict[str, Any] | None:
    n = int(bucket[_N])
    if n <= 0:
        return None
    return {
        "mae": bucket[_ABS] / n,
        "bias_pct": bucket[_BIAS] / bucket[_BN] if bucket[_BN] > 0 else None,
        "n": n,
    }


def _clean_bucket(raw: Any) -> list[float] | None:
    if not isinstance(raw, list) or len(raw) != 4:
        return None
    vals = [_finite(v) for v in raw]
    if any(v is None for v in vals) or vals[_N] <= 0 or vals[_ABS] < 0:  # type: ignore[operator]
        return None
    return [float(v) for v in vals]  # type: ignore[arg-type]


class ErrorTrend:
    """Bounded day/week error aggregates per quantity and forecaster id."""

    def __init__(self) -> None:
        # quantity -> forecaster -> {"days": {iso: bucket}, "weeks": {key: bucket}}
        self._data: dict[str, dict[str, dict[str, dict[str, list[float]]]]] = {}
        self._active: dict[str, str] = {}

    def set_active(self, quantity: str, forecaster_id: str) -> None:
        """Remember which forecaster is in charge of ``quantity``."""
        if quantity in QUANTITIES and forecaster_id:
            self._active[quantity] = str(forecaster_id)

    def record(
        self, quantity: str, forecaster_id: str, day: date, score: ForecastScore
    ) -> bool:
        """Add one scored day; return False when it was ignored (bad input)."""
        if quantity not in QUANTITIES or not forecaster_id:
            return False
        mae = _finite(score.mae_kwh)
        n = int(score.n)
        if mae is None or mae < 0 or n <= 0:
            return False
        bias = _finite(score.bias_pct)
        row = [float(n), mae * n, (bias * n) if bias is not None else 0.0]
        row.append(float(n) if bias is not None else 0.0)
        forecasters = self._data.setdefault(quantity, {})
        if forecaster_id not in forecasters and len(forecasters) >= MAX_FORECASTERS:
            return False
        entry = forecasters.setdefault(forecaster_id, {"days": {}, "weeks": {}})
        _merge(entry["days"].setdefault(day.isoformat(), [0.0] * 4), row)
        _merge(entry["weeks"].setdefault(_week_key(day), [0.0] * 4), row)
        self._prune(entry)
        return True

    @staticmethod
    def _prune(entry: dict[str, dict[str, list[float]]]) -> None:
        for name, limit in (("days", MAX_DAYS), ("weeks", MAX_WEEKS)):
            items = entry[name]
            for key in sorted(items)[:-limit]:
                del items[key]

    def summary(self, now: date | datetime) -> dict[str, Any]:
        """Per quantity and forecaster: 24 h, 7 d, 30 d and weekly values.

        Windows are whole days ending at ``now``'s date: ``7d`` covers the 7
        days up to and including today, ``24h`` the latest recorded day of
        the last two (a day is recorded after it closed).
        """
        today = now.date() if isinstance(now, datetime) else now
        out: dict[str, Any] = {"active": dict(self._active), "quantities": {}}
        for quantity, forecasters in self._data.items():
            per: dict[str, Any] = {}
            for fid, entry in forecasters.items():
                days = {date.fromisoformat(k): v for k, v in entry["days"].items()}
                recent = [d for d in days if today - timedelta(days=1) <= d <= today]
                last = {max(recent): days[max(recent)]} if recent else {}
                per[fid] = {
                    "24h": self._window(last),
                    "7d": self._window(days, today, 7),
                    "30d": self._window(days, today, 30),
                    "weekly": [
                        {"week": key, **(_view(entry["weeks"][key]) or {})}
                        for key in sorted(entry["weeks"])
                        if _view(entry["weeks"][key])
                    ],
                }
            per_sorted = dict(sorted(per.items()))
            if per_sorted:
                out["quantities"][quantity] = per_sorted
        return out

    @staticmethod
    def _window(
        days: Mapping[date, list[float]], today: date | None = None, span: int = 0
    ) -> dict[str, Any] | None:
        total = [0.0] * 4
        for day, bucket in days.items():
            if today is None or today - timedelta(days=span) < day <= today:
                _merge(total, bucket)
        return _view(total)

    def to_dict(self) -> dict[str, Any]:
        return {
            "v": 1,
            "active": dict(self._active),
            "data": {
                q: {
                    f: {
                        "days": {k: list(v) for k, v in e["days"].items()},
                        "weeks": {k: list(v) for k, v in e["weeks"].items()},
                    }
                    for f, e in fs.items()
                }
                for q, fs in self._data.items()
            },
        }

    @classmethod
    def from_dict(cls, raw: Any) -> ErrorTrend:
        """Rebuild from a stored payload; a corrupt one gives an empty trend."""
        trend = cls()
        try:
            trend._load(raw)
        except Exception:
            return cls()
        return trend

    def _load(self, raw: Any) -> None:
        if not isinstance(raw, Mapping) or raw.get("v") != 1:
            return
        active = raw.get("active")
        for q, f in active.items() if isinstance(active, Mapping) else ():
            if isinstance(f, str):
                self.set_active(str(q), f)
        data = raw.get("data")
        for q, fs in data.items() if isinstance(data, Mapping) else ():
            if q not in QUANTITIES or not isinstance(fs, Mapping):
                continue
            for fid, e in list(fs.items())[:MAX_FORECASTERS]:
                if not isinstance(e, Mapping):
                    continue
                entry: dict[str, dict[str, list[float]]] = {"days": {}, "weeks": {}}
                for name, parse in (
                    ("days", date.fromisoformat),
                    ("weeks", _week_start),
                ):
                    items = e.get(name)
                    for key, bucket in (
                        items.items() if isinstance(items, Mapping) else ()
                    ):
                        parse(key)  # raises on a malformed key: whole payload resets
                        clean = _clean_bucket(bucket)
                        if clean is None:
                            raise ValueError("malformed bucket")
                        entry[name][key] = clean
                self._prune(entry)
                self._data.setdefault(q, {})[str(fid)] = entry
