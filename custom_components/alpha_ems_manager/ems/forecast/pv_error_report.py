"""Offline PV forecast error arithmetic per day, quarter and group (pure, shadow).

Only quarters with status ``valid`` and both values present are scored, the same
rule as ``pv_error_metrics``; a null is never read as 0. Bias is
``sum(pred - actual) / sum(actual)``, MAE the mean absolute error and WAPE
``sum |pred - actual| / sum(actual)``. Nothing here reads or writes state.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime

from .pv import BUCKETS, bucket_of
from .pv_day_class import classify_day
from .types import STEP_MINUTES

VALID_STATUS = "valid"
MIN_GROUP_DAYS = 3
_EPOCH = datetime(2000, 1, 1)


def quarter_bucket(index: int) -> str:
    """Day part of a quarter index (local clock, index 0 = 00:00)."""
    minutes = index * STEP_MINUTES
    return bucket_of(_EPOCH.replace(hour=(minutes // 60) % 24, minute=minutes % 60))


def scored_quarters(
    predicted: Sequence[float | None],
    actual: Sequence[float | None],
    status: Sequence[str],
) -> list[tuple[int, float, float]]:
    """Return (index, predicted, actual) of every comparable quarter."""
    out: list[tuple[int, float, float]] = []
    for i in range(min(len(predicted), len(actual), len(status))):
        p, a = predicted[i], actual[i]
        if status[i] == VALID_STATUS and p is not None and a is not None:
            out.append((i, p, a))
    return out


def _stats(pairs: Iterable[tuple[float, float]]) -> dict[str, float | int | None]:
    rows = list(pairs)
    total_a = sum(a for _p, a in rows)
    signed = sum(p - a for p, a in rows)
    absolute = sum(abs(p - a) for p, a in rows)
    n = len(rows)
    return {
        "n": n,
        "signed_error_kwh": signed,
        "absolute_error_kwh": absolute,
        "actual_kwh": total_a,
        "bias": signed / total_a if total_a > 0 else None,
        "mae": absolute / n if n else None,
        "wape": absolute / total_a if total_a > 0 else None,
    }


def day_stats(
    predicted: Sequence[float | None],
    actual: Sequence[float | None],
    status: Sequence[str],
) -> dict[str, float | int | None]:
    """Per-day totals; signed error and WAPE equal ``pv_error_metrics``."""
    return _stats((p, a) for _i, p, a in scored_quarters(predicted, actual, status))


def aggregate(
    days: Sequence[dict], key_of_quarter, key_of_day=None
) -> dict[object, dict]:
    """Pool scored quarters of all days per group key.

    ``key_of_quarter(index)`` groups quarters; ``key_of_day(day)`` (optional)
    groups days. A group reports how many distinct days contributed.
    """
    pooled: dict[object, list[tuple[float, float]]] = {}
    day_sets: dict[object, set[int]] = {}
    for d_no, day in enumerate(days):
        dkey = key_of_day(day) if key_of_day else None
        for i, p, a in scored_quarters(day["predicted"], day["actual"], day["status"]):
            key = (dkey, key_of_quarter(i)) if key_of_day else key_of_quarter(i)
            pooled.setdefault(key, []).append((p, a))
            day_sets.setdefault(key, set()).add(d_no)
    result: dict[object, dict] = {}
    for key, pairs in pooled.items():
        stats = _stats(pairs)
        stats["days"] = len(day_sets[key])
        result[key] = stats
    return result


def per_quarter(days: Sequence[dict]) -> dict[int, dict]:
    return aggregate(days, lambda i: i)  # type: ignore[return-value]


def per_day_part(days: Sequence[dict]) -> dict[str, dict]:
    raw = aggregate(days, quarter_bucket)
    return {b: raw[b] for b in BUCKETS if b in raw}  # type: ignore[misc]


def day_class(day: dict) -> str:
    daylight = [c == "1" for c in day["daylight"]]
    return classify_day(day["actual"], daylight, day["status"])


def per_class(days: Sequence[dict]) -> dict[str, dict]:
    """Pool per weather class (by the actuals-only classifier)."""
    out: dict[str, dict] = {}
    for cls in ("clear", "cloudy", "unknown"):
        subset = [d for d in days if day_class(d) == cls]
        if not subset:
            continue
        stats = aggregate(subset, lambda _i: "all").get("all")
        count = len(subset)
        if stats is None:
            stats = _stats([])
            stats["days"] = 0
        stats["class_days"] = count
        out[cls] = stats
    return out


def missed_eur_summary(days: Sequence[dict]) -> dict[str, float | int]:
    """Sum of ``missed_forecast_eur``; a null is not 0 and is counted apart."""
    values = [
        d["missed_forecast_eur"]
        for d in days
        if d.get("missed_forecast_eur") is not None
    ]
    return {
        "sum_eur": sum(values),
        "days_with_value": len(values),
        "days_without_value": len(days) - len(values),
    }
