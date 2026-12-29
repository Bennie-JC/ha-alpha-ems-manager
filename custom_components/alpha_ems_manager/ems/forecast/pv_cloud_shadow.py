"""Shadow cloudiness factor for the PV forecast (pure Python, diagnostics only).

Closed days are classed ``clear`` or ``cloudy`` by the same classifier the
offline error report uses. A bounded actual/forecast ratio is learned per
``(class, day part)`` with the bounds and alpha of ``ArrayCorrection``. Days of
class ``unknown`` never update a ratio. Nothing here reads or writes state and
nothing feeds planning: the ratio is only shown beside the live series.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .pv import BUCKETS, DEFAULT_ALPHA, FACTOR_MAX, FACTOR_MIN, MIN_FORECAST_KWH
from .pv_day_class import classify_day
from .pv_error_report import quarter_bucket, scored_quarters

CLASSES = ("clear", "cloudy")
MIN_CELL_DAYS = 5


class CloudRatio:
    """Learns an actual/forecast ratio per (class, day part) from closed days."""

    def __init__(self, alpha: float = DEFAULT_ALPHA) -> None:
        if not 0.0 <= alpha <= 1.0:
            raise ValueError("alpha must be within [0, 1]")
        self.alpha = alpha
        self._ratio: dict[tuple[str, str], float] = {}
        self._days: dict[tuple[str, str], int] = {}

    def update_day(
        self,
        day_class: str,
        predicted: Sequence[float | None],
        actual: Sequence[float | None],
        status: Sequence[str],
    ) -> None:
        """Fold one closed day in; an ``unknown`` class changes nothing."""
        if day_class not in CLASSES:
            return
        sums: dict[str, list[float]] = {}
        for i, p, a in scored_quarters(predicted, actual, status):
            acc = sums.setdefault(quarter_bucket(i), [0.0, 0.0])
            acc[0] += a
            acc[1] += p
        for bucket, (actual_sum, forecast_sum) in sums.items():
            if forecast_sum < MIN_FORECAST_KWH:
                continue
            key = (day_class, bucket)
            old = self._ratio.get(key, 1.0)
            new = (1 - self.alpha) * old + self.alpha * (actual_sum / forecast_sum)
            self._ratio[key] = min(FACTOR_MAX, max(FACTOR_MIN, new))
            self._days[key] = self._days.get(key, 0) + 1

    def days(self, day_class: str, bucket: str) -> int:
        return self._days.get((day_class, bucket), 0)

    def ratio(self, day_class: str, bucket: str) -> float | None:
        """The learned ratio, or ``None`` below ``MIN_CELL_DAYS`` days."""
        if self.days(day_class, bucket) < MIN_CELL_DAYS:
            return None
        return self._ratio[(day_class, bucket)]

    def to_dict(self) -> dict[str, Any]:
        return {
            "alpha": self.alpha,
            "cells": [
                [c, b, self._ratio[(c, b)], self._days[(c, b)]]
                for (c, b) in sorted(self._ratio)
            ],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CloudRatio:
        obj = cls(alpha=float(data["alpha"]))
        for c, b, r, n in data["cells"]:
            obj._ratio[(c, b)] = float(r)
            obj._days[(c, b)] = int(n)
        return obj


def _day_class(day: Mapping[str, Any]) -> str:
    return classify_day(day["actual"], day["daylight"], day["status"])


def learn(
    days: Sequence[Mapping[str, Any]], alpha: float = DEFAULT_ALPHA
) -> CloudRatio:
    """Rebuild the ratios from closed days, oldest first.

    Each day holds ``predicted``, ``actual``, ``status`` and ``daylight`` series.
    """
    model = CloudRatio(alpha)
    for day in days:
        model.update_day(
            _day_class(day), day["predicted"], day["actual"], day["status"]
        )
    return model


def cloud_shadow_block(
    days: Sequence[Mapping[str, Any]], alpha: float = DEFAULT_ALPHA
) -> dict[str, Any]:
    """Diagnostics block from closed days, oldest first; the last is yesterday.

    The would-be figures for yesterday use only ratios learned from the days
    before it, so the check is out of sample.
    """
    model = learn(days, alpha)
    cells = {
        c: {
            b: (
                {"status": "ok", "ratio": round(r, 4), "days": model.days(c, b)}
                if (r := model.ratio(c, b)) is not None
                else {"status": "insufficient_days", "days": model.days(c, b)}
            )
            for b in BUCKETS
        }
        for c in CLASSES
    }
    block: dict[str, Any] = {
        "alpha": alpha,
        "bounds": [FACTOR_MIN, FACTOR_MAX],
        "min_days": MIN_CELL_DAYS,
        "classes": cells,
        "yesterday": None,
    }
    if not days:
        return block
    last = days[-1]
    prior = learn(days[:-1], alpha)
    day_class = _day_class(last)
    parts: dict[str, dict[str, float]] = {}
    for i, p, a in scored_quarters(last["predicted"], last["actual"], last["status"]):
        acc = parts.setdefault(quarter_bucket(i), {"live": 0.0, "actual": 0.0})
        acc["live"] += p
        acc["actual"] += a
    out_parts: dict[str, Any] = {}
    for b in BUCKETS:
        acc = parts.get(b)
        if acc is None:
            continue
        ratio = prior.ratio(day_class, b) if day_class in CLASSES else None
        row: dict[str, Any] = {
            "live_kwh": round(acc["live"], 3),
            "actual_kwh": round(acc["actual"], 3),
            "live_error_kwh": round(acc["live"] - acc["actual"], 3),
        }
        if ratio is None:
            row["status"] = "insufficient_days"
        else:
            would = acc["live"] * ratio
            row.update(
                status="ok",
                ratio=round(ratio, 4),
                would_be_kwh=round(would, 3),
                would_be_error_kwh=round(would - acc["actual"], 3),
            )
        out_parts[b] = row
    block["yesterday"] = {"class": day_class, "day_parts": out_parts}
    return block
