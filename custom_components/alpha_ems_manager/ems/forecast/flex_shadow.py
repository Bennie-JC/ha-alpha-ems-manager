"""Pure shadow factor for the base-load part of a flex-route load forecast.

On an installation with a classified flex role the load bias correction is
passive: it only records ``bias_evidence`` rows. This module turns those rows
into a capped *shadow* factor for the base-load part only, and applies it to a
base series while re-adding the unchanged flex add-back
(``factor * base + addback``). Nothing here is wired into the LP series, any
option or any persisted state.

Sign convention: ``bias_pct = 100 x (forecast - actual) / actual``; positive
means over-forecast, so the target factor is ``1 / (1 + bias / 100)``.

A second, shadow-only estimator (``ratio_shadow_factor``) does not use the
evidence rows or eligibility: it is the pooled ratio of measured base load to
LP base load over the previous ``SHADOW_RATIO_WINDOW_DAYS`` closed days,
clamped to ``[SHADOW_RATIO_MIN_FACTOR, 1.0]``. It moves from the first days of
data and only adds fields to the shadow row; ``factor`` is unchanged.

Allowed importers: ``ems_runtime/learned.py`` and ``diagnostics.py`` only. The
LP path (``ems_runner.py``, ``_bias_scaled``) must never import it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import date, timedelta
from typing import Any

from .error_trend import BIAS_MAX_DEVIATION, BiasCorrection

SHADOW_GATE_DAYS = 7
SHADOW_GATE_MAX_WORSE_KWH = 0.5
SHADOW_RATIO_WINDOW_DAYS = 7
SHADOW_RATIO_MIN_FACTOR = 0.5


def _parse_day(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def shadow_factor(rows: Iterable[Mapping[str, Any]], today: date) -> float:
    """Shadow factor for the base-load part; 1.0 without usable evidence."""
    try:
        parsed: list[tuple[date, bool, Any]] = []
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            day = _parse_day(row.get("day"))
            eligible = row.get("eligible")
            if day is None or not isinstance(eligible, bool):
                continue
            parsed.append((day, eligible, row.get("bias_pct")))
        parsed.sort(key=lambda item: item[0])
        state = BiasCorrection()
        for day, eligible, bias_pct in parsed:
            state = state.step_day(day, eligible, bias_pct)
        return float(state.effective(today)[0])
    except Exception:
        return 1.0


def shadow_series(
    base: Sequence[float], addback: Sequence[float], factor: float
) -> list[float]:
    """``factor * base + addback`` as a new list; the add-back is not scaled."""
    try:
        factor = float(factor)
    except (TypeError, ValueError):
        factor = 1.0
    if factor != factor:
        factor = 1.0
    factor = min(max(factor, 1.0 - BIAS_MAX_DEVIATION), 1.0 + BIAS_MAX_DEVIATION)
    return [factor * b + a for b, a in zip(base, addback, strict=True)]


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if value == value and abs(value) != float("inf") else None


def ratio_shadow_factor(prior_rows: Iterable[Mapping[str, Any]], day: date) -> float:
    """Pooled ratio of actual to LP base load over the prior window, clamped.

    Uses rows of days strictly before ``day`` and within the last
    ``SHADOW_RATIO_WINDOW_DAYS`` calendar days that carry ``lp_base_kwh`` and
    ``actual_base_kwh``. Returns 1.0 without usable rows; never raises.
    """
    try:
        first = day - timedelta(days=SHADOW_RATIO_WINDOW_DAYS)
        lp_sum = 0.0
        actual_sum = 0.0
        for row in prior_rows:
            if not isinstance(row, Mapping):
                continue
            d = _parse_day(row.get("day"))
            lp = _number(row.get("lp_base_kwh"))
            actual = _number(row.get("actual_base_kwh"))
            if d is None or lp is None or actual is None:
                continue
            if not first <= d < day:
                continue
            lp_sum += lp
            actual_sum += actual
        if lp_sum <= 0:
            return 1.0
        ratio = actual_sum / lp_sum
        return min(max(ratio, SHADOW_RATIO_MIN_FACTOR), 1.0)
    except Exception:
        return 1.0


def quarter_metrics(pairs: Any, factor: float = 1.0) -> dict[str, float | None]:
    """Bias, WAPE and under-forecast (percent) of ``factor * lp_base`` per quarter.

    ``pairs`` are ``[lp_base, actual_base]``. ``wape_pct = 100 * sum|f - a| /
    sum a``; ``bias_pct = 100 * (sum f - sum a) / sum a``; ``under_pct`` is
    ``100 * (sum a - sum f) / sum a`` (positive when under-forecast). All are
    ``None`` without usable pairs or with a non-positive actual total.
    """
    empty: dict[str, float | None] = {
        "bias_pct": None,
        "wape_pct": None,
        "under_pct": None,
    }
    try:
        factor = float(factor)
        f_sum = a_sum = abs_err = 0.0
        for pair in pairs:
            f = _number(pair[0])
            a = _number(pair[1])
            if f is None or a is None:
                continue
            f *= factor
            f_sum += f
            a_sum += a
            abs_err += abs(f - a)
        if a_sum <= 0 or a_sum != a_sum:
            return empty
        return {
            "bias_pct": round(100 * (f_sum - a_sum) / a_sum, 2),
            "wape_pct": round(100 * abs_err / a_sum, 2),
            "under_pct": round(100 * (a_sum - f_sum) / a_sum, 2),
        }
    except Exception:
        return empty


def shadow_day_row(
    alignment_row: Mapping[str, Any],
    evidence_rows: Iterable[Mapping[str, Any]],
    prior_rows: Iterable[Mapping[str, Any]] = (),
) -> dict[str, Any] | None:
    """Counterfactual row of one closed flex day (kWh only); None if incomplete.

    ``target = actual_base + addback``; ``shadow = factor * (lp - addback) +
    addback``; ``improvement = |lp - target| - |shadow - target|`` (positive:
    the shadow was closer). The factor uses evidence of strictly earlier days.
    The additive ``ratio_*`` fields come from ``ratio_shadow_factor`` over
    ``prior_rows``: ``ratio_shadow = ratio_factor * lp_base + addback``.
    """
    try:
        day = _parse_day(alignment_row.get("day"))
        lp = _number(alignment_row.get("lp_load_kwh"))
        addback = _number(alignment_row.get("addback_kwh"))
        actual = _number(alignment_row.get("actual_base_kwh"))
        if day is None or lp is None or addback is None or actual is None:
            return None
        earlier = [
            r
            for r in evidence_rows
            if isinstance(r, Mapping)
            and (d := _parse_day(r.get("day"))) is not None
            and d < day
        ]
        factor = shadow_factor(earlier, day)
        shadow = shadow_series([lp - addback], [addback], factor)[0]
        target = actual + addback
        lp_base = lp - addback
        ratio_factor = ratio_shadow_factor(prior_rows, day)
        row = {
            "day": day.isoformat(),
            "factor": round(factor, 4),
            "lp_kwh": round(lp, 4),
            "shadow_kwh": round(shadow, 4),
            "target_kwh": round(target, 4),
            "improvement_kwh": round(abs(lp - target) - abs(shadow - target), 4),
            "addback_kwh": round(addback, 4),
            "actual_base_kwh": round(actual, 4),
            "lp_base_kwh": round(lp_base, 4),
            "ratio_factor": round(ratio_factor, 4),
            "ratio_shadow_kwh": round(ratio_factor * lp_base + addback, 4),
            "day_type": "weekend" if day.weekday() >= 5 else "workday",
        }
        pairs = alignment_row.get("base_quarters")
        if isinstance(pairs, list) and pairs:
            raw = quarter_metrics(pairs, 1.0)
            corrected = quarter_metrics(pairs, ratio_factor)
            row["bias_raw_pct"] = raw["bias_pct"]
            row["bias_corrected_pct"] = corrected["bias_pct"]
            row["wape_raw_pct"] = raw["wape_pct"]
            row["wape_corrected_pct"] = corrected["wape_pct"]
            row["under_corrected_pct"] = corrected["under_pct"]
        return row
    except Exception:
        return None


def shadow_gate(
    rows: Iterable[Mapping[str, Any]],
    *,
    min_days: int = SHADOW_GATE_DAYS,
    max_worse_kwh: float = SHADOW_GATE_MAX_WORSE_KWH,
) -> dict[str, Any]:
    """Read-only verdict: has the shadow earned a look for activation?

    Walks the rows from the newest day backwards. The streak counts
    consecutive calendar days with ``improvement_kwh > 0``; a missing day, a
    zero, ``None`` or slightly negative value ends it. A day worse than
    ``-max_worse_kwh`` ends it and, while the streak is still too short, marks
    the verdict ``blocked``. Nothing uses the verdict: it only reports.
    """
    parsed: list[tuple[date, float | None]] = []
    try:
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            day = _parse_day(row.get("day"))
            if day is not None:
                parsed.append((day, _number(row.get("improvement_kwh"))))
    except Exception:
        parsed = []
    parsed.sort(key=lambda item: item[0])
    streak: list[float] = []
    blocker: float | None = None
    prev: date | None = None
    for day, imp in reversed(parsed):
        if prev is not None and day != prev - timedelta(days=1):
            break
        if imp is not None and imp < -max_worse_kwh:
            blocker = imp
            break
        if imp is None or imp <= 0:
            break
        streak.append(imp)
        prev = day
    days = len(streak)
    if days >= min_days:
        status = "passed"
    elif blocker is not None:
        status = "blocked"
    else:
        status = "collecting"
    worst = min([*streak, *([] if blocker is None else [blocker])], default=None)
    return {
        "status": status,
        "streak_days": days,
        "required_days": min_days,
        "worst_kwh": None if worst is None else round(worst, 4),
        "mean_improvement_kwh": (round(sum(streak) / days, 4) if days else None),
    }
