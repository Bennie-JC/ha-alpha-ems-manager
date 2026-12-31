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

A third, faster shadow estimator uses the same function with a
``SHADOW_FAST_WINDOW_DAYS`` window and writes the ``ratio2_*`` row fields. It
shares the raw baselines (``bias_raw_pct``, ``wape_raw_pct``) and never steers
the forecast.

``absence_flag`` marks a run of closed days whose measured base load is clearly
below the learned baseline ratio (absence or holiday-like low load). It only
writes the ``absence_*`` row fields and never changes a forecast.

``intraday_replay_factors`` replays a faster intraday re-anchoring over a closed
day (cumulative pooled ratio, cap ``[0.5, 1.5]``) and writes the
``intraday_*_corrected_pct`` row fields. It never touches the live layers.

Allowed importers: ``ems_runtime/learned.py`` and ``diagnostics.py`` only. The
LP path (``ems_runner.py``, ``_bias_scaled``) must never import it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import date, timedelta
from itertools import pairwise
from typing import Any

from .error_trend import (
    BIAS_MAX_DEVIATION,
    INTRADAY_SHRINK_QUARTERS,
    BiasCorrection,
)

SHADOW_GATE_DAYS = 7
SHADOW_GATE_MAX_WORSE_KWH = 0.5
SHADOW_RATIO_WINDOW_DAYS = 7
SHADOW_FAST_WINDOW_DAYS = 2
SHADOW_RATIO_MIN_FACTOR = 0.5
INTRADAY_SHADOW_MIN_QUARTERS = 8
INTRADAY_SHADOW_MIN_FACTOR = 0.5
INTRADAY_SHADOW_MAX_FACTOR = 1.5
INTRADAY_SHADOW_DAY_QUARTERS = (92, 96, 100)
ABSENCE_BASELINE_DAYS = 28
ABSENCE_TEST_DAYS = 2
ABSENCE_MIN_BASELINE_ROWS = 5
ABSENCE_RELATIVE_MAX = 0.85
ABSENCE_RELATIVE_RELEASE = 0.93
# Outlier rule and change point (shadow only, untuned). Ratios are actual / LP
# base load per day; the baseline is the median of the earlier days in the window.
OUTLIER_BASELINE_DAYS = 14
OUTLIER_MIN_BASELINE_DAYS = 3
OUTLIER_LOW_FACTOR = 0.5
OUTLIER_HIGH_FACTOR = 2.0
CHANGE_POINT_DAYS = 3
CHANGE_POINT_MIN_DEVIATION = 0.2
PROMOTION_MIN_DAYS = 7
PROMOTION_MAX_ABS_BIAS_PCT = 10.0
PROMOTION_MIN_WAPE_GAIN_PP = 5.0
PROMOTION_MIN_DAYS_BETTER = 5
PROMOTION_MAX_UNDER_PCT = 5.0


def _promotion_metric_keys(prefix: str = "") -> tuple[str, str, str, str, str]:
    """Row fields the gate reads: shared raw ones, prefixed corrected ones."""
    return (
        "bias_raw_pct",
        f"{prefix}bias_corrected_pct",
        "wape_raw_pct",
        f"{prefix}wape_corrected_pct",
        f"{prefix}under_corrected_pct",
    )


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


def ratio_shadow_factor(
    prior_rows: Iterable[Mapping[str, Any]],
    day: date,
    window_days: int = SHADOW_RATIO_WINDOW_DAYS,
) -> float:
    """Pooled ratio of actual to LP base load over the prior window, clamped.

    Uses rows of days strictly before ``day`` and within the last
    ``window_days`` calendar days (default ``SHADOW_RATIO_WINDOW_DAYS``) that
    carry ``lp_base_kwh`` and ``actual_base_kwh``. Returns 1.0 without usable
    rows; never raises.
    """
    try:
        first = day - timedelta(days=window_days)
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


def _day_ratio(row: Mapping[str, Any]) -> float | None:
    lp = _number(row.get("lp_base_kwh"))
    actual = _number(row.get("actual_base_kwh"))
    if lp is None or actual is None or lp <= 0:
        return None
    return actual / lp


ROBUST_BAND_LOW = 0.67
ROBUST_BAND_HIGH = 1.5
ROBUST_MIN_DAYS = 3


def robust_shadow_factor(
    prior_rows: Iterable[Mapping[str, Any]],
    day: date,
    window_days: int = SHADOW_RATIO_WINDOW_DAYS,
) -> tuple[float, list[str], bool]:
    """Outlier-robust pooled ratio: ``(factor, excluded_days, fallback)``.

    Takes the window rows of ``ratio_shadow_factor`` and leaves out every day
    whose own ratio lies outside ``ROBUST_BAND_LOW`` to ``ROBUST_BAND_HIGH``
    times the median day ratio of the window. That drops high-load outliers
    (candidate EV/boiler days) and low-load days. ``absence_flag`` only
    detects low-load runs against an older baseline; this band is symmetric
    and independent of it, so an absence day may be left out by both. The
    remaining days are pooled and clamped exactly like ``ratio_shadow_factor``
    (floor ``SHADOW_RATIO_MIN_FACTOR``, cap 1.0). With fewer than
    ``ROBUST_MIN_DAYS`` days left the plain ratio factor is returned and
    ``fallback`` is True. Never raises; shadow only.
    """
    plain = ratio_shadow_factor(prior_rows, day, window_days)
    try:
        first = day - timedelta(days=window_days)
        entries: list[tuple[date, float, float, float]] = []
        for row in prior_rows:
            if not isinstance(row, Mapping):
                continue
            d = _parse_day(row.get("day"))
            ratio = _day_ratio(row)
            if d is None or ratio is None or not first <= d < day:
                continue
            entries.append(
                (d, ratio, float(row["lp_base_kwh"]), float(row["actual_base_kwh"]))
            )
        if not entries:
            return plain, [], True
        ratios = sorted(e[1] for e in entries)
        mid = len(ratios) // 2
        median = ratios[mid] if len(ratios) % 2 else (ratios[mid - 1] + ratios[mid]) / 2
        kept = [
            e
            for e in entries
            if ROBUST_BAND_LOW * median <= e[1] <= ROBUST_BAND_HIGH * median
        ]
        excluded = sorted(
            e[0].isoformat()
            for e in entries
            if not ROBUST_BAND_LOW * median <= e[1] <= ROBUST_BAND_HIGH * median
        )
        lp_sum = sum(e[2] for e in kept)
        if len(kept) < ROBUST_MIN_DAYS or lp_sum <= 0:
            return plain, excluded, True
        ratio = sum(e[3] for e in kept) / lp_sum
        return min(max(ratio, SHADOW_RATIO_MIN_FACTOR), 1.0), excluded, False
    except Exception:
        return plain, [], True


def absence_flag(
    prior_rows: Iterable[Mapping[str, Any]], day: date
) -> tuple[bool, int, float | None]:
    """Detect absence-like low base load before ``day``: (flag, days, ratio).

    Baseline: pooled ``actual_base / lp_base`` of rows in the
    ``ABSENCE_BASELINE_DAYS`` calendar days before ``day``, excluding the
    ``ABSENCE_TEST_DAYS`` most recent days and rows that carry
    ``absence_flag`` true (at least ``ABSENCE_MIN_BASELINE_ROWS`` rows, else no
    flag). A tested day is low below ``ABSENCE_RELATIVE_MAX`` times the baseline
    and back from ``ABSENCE_RELATIVE_RELEASE``. The flag needs both tested days
    low; once the previous row is flagged it stays until the latest day is
    back. ``days`` counts the consecutive low days ending the day before
    ``day``; ``ratio`` is the latest day's ratio relative to the baseline.
    Never raises.
    """
    none: tuple[bool, int, float | None] = (False, 0, None)
    try:
        by_day: dict[date, Mapping[str, Any]] = {}
        for row in prior_rows:
            if not isinstance(row, Mapping):
                continue
            d = _parse_day(row.get("day"))
            if d is not None and d < day:
                by_day[d] = row
        first = day - timedelta(days=ABSENCE_BASELINE_DAYS)
        last = day - timedelta(days=ABSENCE_TEST_DAYS + 1)
        lp_sum = actual_sum = 0.0
        count = 0
        for d, row in by_day.items():
            if not first <= d <= last or row.get("absence_flag") is True:
                continue
            if _day_ratio(row) is None:
                continue
            lp_sum += _number(row.get("lp_base_kwh")) or 0.0
            actual_sum += _number(row.get("actual_base_kwh")) or 0.0
            count += 1
        if count < ABSENCE_MIN_BASELINE_ROWS or lp_sum <= 0 or actual_sum <= 0:
            return none
        baseline = actual_sum / lp_sum

        def relative(offset: int) -> float | None:
            row = by_day.get(day - timedelta(days=offset))
            ratio = _day_ratio(row) if row is not None else None
            return None if ratio is None else ratio / baseline

        latest = relative(1)
        if latest is None:
            return none
        held = by_day.get(day - timedelta(days=1), {}).get("absence_flag") is True
        # While held, a day in the dead band (below release) still counts.
        limit = ABSENCE_RELATIVE_RELEASE if held else ABSENCE_RELATIVE_MAX
        days = 0
        for offset in range(1, ABSENCE_BASELINE_DAYS):
            rel = relative(offset)
            if rel is None or rel >= limit:
                break
            days += 1
        previous = relative(2)
        if held:
            flag = latest < ABSENCE_RELATIVE_RELEASE
        else:
            flag = (
                latest < ABSENCE_RELATIVE_MAX
                and previous is not None
                and previous < ABSENCE_RELATIVE_MAX
            )
        return flag, (days if flag else 0), round(latest, 4)
    except Exception:
        return none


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


def intraday_replay_factors(pairs: Any) -> list[float]:
    """One shadow factor per quarter from the quarters elapsed before it.

    Quarter ``i`` only sees pairs ``0..i-1`` (no lookahead). Pairs with
    non-finite values or ``lp_base <= 0`` are skipped and do not count in
    ``n``. Below ``INTRADAY_SHADOW_MIN_QUARTERS`` the factor is 1.0; else it is
    the formula of ``error_trend.intraday_factors`` (``1 + n/(n+16) *
    (ratio - 1)``) clamped to the wider shadow cap.
    """
    factors: list[float] = []
    n = 0
    f_sum = a_sum = 0.0
    for pair in pairs:
        factor = 1.0
        if n >= INTRADAY_SHADOW_MIN_QUARTERS and f_sum > 0:
            weight = n / (n + INTRADAY_SHRINK_QUARTERS)
            factor = 1 + weight * (a_sum / f_sum - 1)
            factor = min(
                INTRADAY_SHADOW_MAX_FACTOR, max(INTRADAY_SHADOW_MIN_FACTOR, factor)
            )
        factors.append(factor)
        try:
            f = _number(pair[0])
            a = _number(pair[1])
        except Exception:
            continue
        if f is None or a is None or f <= 0:
            continue
        n += 1
        f_sum += f
        a_sum += a
    return factors


def _intraday_metrics(pairs: Any) -> dict[str, float | None] | None:
    """Metrics of the day with per-quarter intraday factors; None if unusable."""
    if (
        not isinstance(pairs, list)
        or len(pairs) not in INTRADAY_SHADOW_DAY_QUARTERS
        or any(
            not isinstance(p, (list, tuple))
            or len(p) < 2
            or _number(p[0]) is None
            or _number(p[1]) is None
            for p in pairs
        )
    ):
        return None
    factors = intraday_replay_factors(pairs)
    scaled = [[f * p[0], p[1]] for f, p in zip(factors, pairs, strict=True)]
    return quarter_metrics(scaled, 1.0)


LIVE_VS_SHADOW_DAYS = 7
_LIVE_VS_SHADOW_FIELDS = {
    "raw": ("bias_raw_pct", "wape_raw_pct"),
    "ratio": ("bias_corrected_pct", "wape_corrected_pct"),
    "ratio2": ("ratio2_bias_corrected_pct", "ratio2_wape_corrected_pct"),
    "intraday": ("intraday_bias_corrected_pct", "intraday_wape_corrected_pct"),
}


def _mean2(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 2) if values else None


def live_vs_shadow(
    rows: Iterable[Mapping[str, Any]], n: int = LIVE_VS_SHADOW_DAYS
) -> dict[str, Any]:
    """Read-only summary of live (raw) versus shadow load forecast, last ``n`` days.

    Per variant: ``bias_pct`` is the mean signed daily bias (positive = over-
    forecast), ``wape_pct`` the mean daily WAPE, ``mae_bias_pct`` the mean of
    the absolute daily bias and ``days_used`` the days that had the variant's
    fields. A day lacking a field is skipped for that field only. Fewer than
    ``n`` usable days (a day with any stored metric) gives ``collecting`` with
    ``days_found`` and null variant values (``days_used`` 0).
    """
    usable = [
        r
        for r in rows
        if isinstance(r, Mapping)
        and any(
            _number(r.get(f)) is not None
            for fields in _LIVE_VS_SHADOW_FIELDS.values()
            for f in fields
        )
    ][-n:]
    ready = len(usable) >= n
    variants: dict[str, dict[str, Any]] = {}
    for name, (bias_key, wape_key) in _LIVE_VS_SHADOW_FIELDS.items():
        if not ready:
            variants[name] = {
                "bias_pct": None,
                "wape_pct": None,
                "mae_bias_pct": None,
                "days_used": 0,
            }
            continue
        biases = [v for r in usable if (v := _number(r.get(bias_key))) is not None]
        wapes = [v for r in usable if (v := _number(r.get(wape_key))) is not None]
        variants[name] = {
            "bias_pct": _mean2(biases),
            "wape_pct": _mean2(wapes),
            "mae_bias_pct": _mean2([abs(v) for v in biases]),
            "days_used": len(biases),
        }
    return {
        "status": "ready" if ready else "collecting",
        "days_found": len(usable),
        "window_days": n,
        **variants,
    }


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def _baseline_ratio(
    history: Iterable[tuple[date, float]], before: date
) -> float | None:
    """Median day ratio of the window before ``before``; None if too few days."""
    first = before - timedelta(days=OUTLIER_BASELINE_DAYS)
    values = [r for d, r in history if first <= d < before]
    if len(values) < OUTLIER_MIN_BASELINE_DAYS:
        return None
    base = _median(values)
    return base if base > 0 else None


def is_outlier_day(
    ratio: float | None, history: Iterable[tuple[date, float]], day: date
) -> bool:
    """True when one day's actual/LP ratio is far off the median of earlier days.

    ``history`` holds (day, ratio) pairs; only days before ``day`` count. Needs
    ``OUTLIER_MIN_BASELINE_DAYS`` earlier days, else False. Pure, never raises.
    """
    try:
        if ratio is None:
            return False
        base = _baseline_ratio(history, day)
        if base is None:
            return False
        rel = ratio / base
        return rel < OUTLIER_LOW_FACTOR or rel > OUTLIER_HIGH_FACTOR
    except Exception:
        return False


def change_point(history: Iterable[tuple[date, float]]) -> bool:
    """True when the newest ``CHANGE_POINT_DAYS`` days form a real level change.

    The days must be consecutive calendar days, all deviating from the median of
    the earlier days by at least ``CHANGE_POINT_MIN_DEVIATION`` in the same
    direction. ``history`` is chronological and ends with the day under test.
    Pure, never raises.
    """
    try:
        pairs = sorted(history, key=lambda p: p[0])
        if len(pairs) < CHANGE_POINT_DAYS + OUTLIER_MIN_BASELINE_DAYS:
            return False
        tail = pairs[-CHANGE_POINT_DAYS:]
        for (a, _), (b, _) in pairwise(tail):
            if (b - a).days != 1:
                return False
        base = _baseline_ratio(pairs[:-CHANGE_POINT_DAYS], tail[0][0])
        if base is None:
            return False
        rel = [r / base - 1.0 for _, r in tail]
        up = all(x >= CHANGE_POINT_MIN_DEVIATION for x in rel)
        down = all(x <= -CHANGE_POINT_MIN_DEVIATION for x in rel)
        return up or down
    except Exception:
        return False


def _rule_factor(
    prior_rows: list[Mapping[str, Any]], day: date, window_days: int, adopt: bool
) -> float:
    """Ratio factor with the rule: outlier days left out unless a change is adopted."""
    rows = (
        prior_rows if adopt else [r for r in prior_rows if r.get("outlier") is not True]
    )
    return ratio_shadow_factor(rows, day, window_days=window_days)


def outlier_rule_fields(
    prior_rows: list[Mapping[str, Any]], day: date, lp_base: float, actual: float
) -> dict[str, Any]:
    """Shadow decision of the outlier rule and change point for one closed day."""
    history = []
    for r in prior_rows:
        d = _parse_day(r.get("day"))
        ratio = _day_ratio(r)
        if d is not None and d < day and ratio is not None:
            history.append((d, ratio))
    own = actual / lp_base if lp_base > 0 else None
    raw_outlier = is_outlier_day(own, history, day)
    changed = own is not None and change_point([*history, (day, own)])
    outlier = raw_outlier and not changed
    # On a real change the recent days are adopted at the fast window.
    window_7d = SHADOW_FAST_WINDOW_DAYS if changed else SHADOW_RATIO_WINDOW_DAYS

    def err(factor: float) -> float:
        return round(abs(factor * lp_base - actual), 4)

    return {
        "outlier": outlier,
        "change_point": changed,
        "would_adopt": not outlier,
        "err_24h_without_rule_kwh": err(ratio_shadow_factor(prior_rows, day, 1)),
        "err_24h_with_rule_kwh": err(_rule_factor(prior_rows, day, 1, changed)),
        "err_7d_without_rule_kwh": err(ratio_shadow_factor(prior_rows, day)),
        "err_7d_with_rule_kwh": err(_rule_factor(prior_rows, day, window_7d, changed)),
    }


def outlier_rule_summary(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Read-only report of the rule; flagged outlier days are left out of the means."""
    keys = ("24h", "7d")
    days = [r for r in rows if isinstance(r, Mapping) and "outlier" in r]
    kept = [r for r in days if r.get("outlier") is not True]
    out: dict[str, Any] = {
        "days_with_rule": len(days),
        "outlier_days": len(days) - len(kept),
        "change_point_days": sum(1 for r in days if r.get("change_point") is True),
        "evaluated_days": len(kept),
        "days": [
            {
                k: r.get(k)
                for k in (
                    "day",
                    "outlier",
                    "would_adopt",
                    "change_point",
                    *(
                        f"err_{h}_{w}_rule_kwh"
                        for h in keys
                        for w in ("without", "with")
                    ),
                )
            }
            for r in days
        ],
    }
    for h in keys:
        for w in ("without", "with"):
            vals = [
                v
                for r in kept
                if (v := _number(r.get(f"err_{h}_{w}_rule_kwh"))) is not None
            ]
            out[f"mean_err_{h}_{w}_rule_kwh"] = (
                round(sum(vals) / len(vals), 4) if vals else None
            )
    return out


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
        prior_rows = list(prior_rows)
        ratio_factor = ratio_shadow_factor(prior_rows, day)
        ratio2_factor = ratio_shadow_factor(
            prior_rows, day, window_days=SHADOW_FAST_WINDOW_DAYS
        )
        robust_factor, robust_excluded, robust_fallback = robust_shadow_factor(
            prior_rows, day
        )
        absent, absent_days, absent_ratio = absence_flag(prior_rows, day)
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
            "ratio2_factor": round(ratio2_factor, 4),
            "ratio2_shadow_kwh": round(ratio2_factor * lp_base + addback, 4),
            "robust_factor": round(robust_factor, 4),
            "robust_shadow_kwh": round(robust_factor * lp_base + addback, 4),
            "robust_excluded_days": robust_excluded,
            "robust_fallback": robust_fallback,
            "day_type": "weekend" if day.weekday() >= 5 else "workday",
            "absence_flag": absent,
            "absence_days": absent_days,
            "absence_ratio": absent_ratio,
            **outlier_rule_fields(prior_rows, day, lp_base, actual),
        }
        attribution = alignment_row.get("attribution")
        if isinstance(attribution, Mapping):
            row["attribution"] = {
                name: dict(attribution[name])
                for name in ATTRIBUTION_PARTS
                if isinstance(attribution.get(name), Mapping)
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
            fast = quarter_metrics(pairs, ratio2_factor)
            row["ratio2_bias_corrected_pct"] = fast["bias_pct"]
            row["ratio2_wape_corrected_pct"] = fast["wape_pct"]
            row["ratio2_under_corrected_pct"] = fast["under_pct"]
            robust = quarter_metrics(pairs, robust_factor)
            row["robust_bias_corrected_pct"] = robust["bias_pct"]
            row["robust_wape_corrected_pct"] = robust["wape_pct"]
            row["robust_under_corrected_pct"] = robust["under_pct"]
        intraday = _intraday_metrics(pairs)
        if intraday is not None:
            row["intraday_bias_corrected_pct"] = intraday["bias_pct"]
            row["intraday_wape_corrected_pct"] = intraday["wape_pct"]
            row["intraday_under_corrected_pct"] = intraday["under_pct"]
        return row
    except Exception:
        return None


ATTRIBUTION_PARTS = ("immature", "mature")


def _attribution_part(
    row: Mapping[str, Any], name: str
) -> tuple[float, float, int] | None:
    part = (row.get("attribution") or {}).get(name)
    if not isinstance(part, Mapping):
        return None
    lp = _number(part.get("lp_base_kwh"))
    actual = _number(part.get("actual_base_kwh"))
    n = part.get("n_quarters")
    if lp is None or actual is None or not isinstance(n, int):
        return None
    return lp, actual, n


def _attribution_group(rows: list[Mapping[str, Any]]) -> dict[str, Any]:
    """Pooled bias and error share per part over ``rows`` (all with attribution)."""
    sums = {name: [0.0, 0.0, 0] for name in ATTRIBUTION_PARTS}
    for row in rows:
        for name in ATTRIBUTION_PARTS:
            part = _attribution_part(row, name)
            if part is not None:
                for i in range(3):
                    sums[name][i] += part[i]
    errors = {n: abs(s[0] - s[1]) for n, s in sums.items()}
    total = sum(errors.values())
    out: dict[str, Any] = {"days_used": len(rows)}
    for name, (lp, actual, n) in sums.items():
        out[name] = {
            "lp_base_kwh": round(lp, 4),
            "actual_base_kwh": round(actual, 4),
            "n_quarters": n,
            "bias_pct": round(100 * (lp - actual) / actual, 2) if actual > 0 else None,
            "error_share_pct": (
                round(100 * errors[name] / total, 2) if total > 0 else None
            ),
        }
    return out


def attribution_summary(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Pooled base-forecast bias per cause, overall and per ``day_type``.

    Causes: ``immature`` (quarters whose add-back was skipped) and ``mature``
    (the others). ``bias_pct = (sum lp_base - sum actual) / sum actual``;
    ``error_share_pct`` is the part's share of the summed absolute pooled
    errors of both parts (they add to 100, null when that total is 0). Rows
    without ``attribution`` (older days) are skipped. Diagnostics only.
    """
    usable = [
        r
        for r in rows
        if isinstance(r, Mapping) and isinstance(r.get("attribution"), Mapping)
    ]
    out = _attribution_group(usable)
    for day_type in ("workday", "weekend"):
        out[day_type] = _attribution_group(
            [r for r in usable if r.get("day_type") == day_type]
        )
    return out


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


def promotion_thresholds() -> dict[str, float | int]:
    """The promotion constants, echoed in the diagnostics block."""
    return {
        "min_days": PROMOTION_MIN_DAYS,
        "max_abs_bias_pct": PROMOTION_MAX_ABS_BIAS_PCT,
        "min_wape_gain_pp": PROMOTION_MIN_WAPE_GAIN_PP,
        "min_days_better": PROMOTION_MIN_DAYS_BETTER,
        "max_under_pct": PROMOTION_MAX_UNDER_PCT,
    }


def promotion_status(
    rows: Iterable[Mapping[str, Any]], *, prefix: str = ""
) -> dict[str, Any]:
    """Read-only: has the ratio-corrected base series earned activation?

    Uses rows with the per-quarter metric fields, a valid ``day_type`` and a
    positive ``actual_base_kwh`` (one per calendar day, the last wins). The
    window is the newest run of consecutive calendar days, capped at
    ``PROMOTION_MIN_DAYS``. Pooled values weight each day by
    ``actual_base_kwh``. ``prefix`` selects the corrected fields of another
    shadow estimator (``ratio2_``, ``intraday_``); the raw fields and the
    thresholds are shared. Nothing reads ``criterion_met``; it only reports.
    Never raises.
    """
    keys = _promotion_metric_keys(prefix)
    bias_corr_k, wape_corr_k, under_corr_k = keys[1], keys[3], keys[4]
    by_day: dict[date, dict[str, Any]] = {}
    try:
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            day = _parse_day(row.get("day"))
            weight = _number(row.get("actual_base_kwh"))
            if day is None or weight is None or weight <= 0:
                continue
            if row.get("day_type") not in ("workday", "weekend"):
                continue
            metrics = {k: _number(row.get(k)) for k in keys}
            if any(v is None for v in metrics.values()):
                continue
            by_day[day] = {"w": weight, "type": row["day_type"], **metrics}
    except Exception:
        by_day = {}
    window: list[date] = []
    if by_day:
        cur = max(by_day)
        while cur in by_day:
            window.append(cur)
            cur -= timedelta(days=1)
    run = len(window)
    window = sorted(window[:PROMOTION_MIN_DAYS])
    items = [by_day[d] for d in window]
    total = sum(i["w"] for i in items)

    def pooled(key: str) -> float | None:
        if not items:
            return None
        return round(sum(i["w"] * i[key] for i in items) / total, 2)

    bias_raw = pooled("bias_raw_pct")
    bias_corr = pooled(bias_corr_k)
    wape_raw = pooled("wape_raw_pct")
    wape_corr = pooled(wape_corr_k)
    days_better = sum(1 for i in items if i[wape_corr_k] < i["wape_raw_pct"])
    worst_under = max((i[under_corr_k] for i in items), default=None)
    workdays = sum(1 for i in items if i["type"] == "workday")
    weekend = sum(1 for i in items if i["type"] == "weekend")
    thresholds = promotion_thresholds()
    if run < PROMOTION_MIN_DAYS:
        reason = "collecting_days"
    elif workdays == 0 or weekend == 0:
        reason = "missing_day_type"
    elif abs(bias_corr) > PROMOTION_MAX_ABS_BIAS_PCT:
        reason = "bias_too_high"
    elif wape_raw - wape_corr < PROMOTION_MIN_WAPE_GAIN_PP:
        reason = "wape_gain_too_small"
    elif days_better < PROMOTION_MIN_DAYS_BETTER:
        reason = "too_few_days_better"
    elif worst_under > PROMOTION_MAX_UNDER_PCT:
        reason = "under_forecast_risk"
    else:
        reason = "met"
    return {
        "days": run,
        "window_days": [d.isoformat() for d in window],
        "workdays": workdays,
        "weekend_days": weekend,
        "bias_raw": bias_raw,
        "bias_corrected": bias_corr,
        "wape_raw": wape_raw,
        "wape_corrected": wape_corr,
        "days_better": days_better,
        "worst_under_pct": worst_under,
        "thresholds": thresholds,
        "criterion_met": reason == "met",
        "reason": reason,
    }


def flagged_days_summary(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Fast vs slow corrected WAPE on days the absence detector flagged.

    Read-only report. Only rows with ``absence_flag`` true and both WAPE
    values present count. Never raises.
    """
    days: list[dict[str, Any]] = []
    try:
        for row in rows:
            if not isinstance(row, Mapping) or row.get("absence_flag") is not True:
                continue
            day = _parse_day(row.get("day"))
            fast = _number(row.get("ratio2_wape_corrected_pct"))
            slow = _number(row.get("wape_corrected_pct"))
            if day is None or fast is None or slow is None:
                continue
            days.append(
                {"day": day.isoformat(), "fast_wape_pct": fast, "slow_wape_pct": slow}
            )
    except Exception:
        days = []
    days.sort(key=lambda d: d["day"])
    return {
        "count": len(days),
        "fast_better": sum(1 for d in days if d["fast_wape_pct"] < d["slow_wape_pct"]),
        "days": days,
    }


def day_errors(row: Mapping[str, Any]) -> tuple[float, float] | None:
    """Daily-total (raw, corrected) absolute base errors of one shadow row.

    raw = ``|lp_base - actual_base|``; corrected =
    ``|(ratio_shadow - addback) - actual_base|``. None if a field is missing.
    """
    try:
        lp_base = _number(row.get("lp_base_kwh"))
        shadow = _number(row.get("ratio_shadow_kwh"))
        addback = _number(row.get("addback_kwh"))
        actual = _number(row.get("actual_base_kwh"))
        if None in (lp_base, shadow, addback, actual):
            return None
        return abs(lp_base - actual), abs((shadow - addback) - actual)
    except Exception:
        return None


def indicative_eur(
    day_forecast_load_eur: Any, raw_abs_err_kwh: Any, corrected_abs_err_kwh: Any
) -> float | None:
    """Apportioned euro saving of the corrected base series for one day.

    Indicative only: the regret attribution apportions regret per cause, it is
    not an exact counterfactual. The ``forecast_load`` euro share is scaled by
    ``corrected_err / raw_err``; the saving is the share minus that value.
    None when the raw error is 0 or any input is missing.
    """
    eur = _number(day_forecast_load_eur)
    raw = _number(raw_abs_err_kwh)
    corrected = _number(corrected_abs_err_kwh)
    if eur is None or raw is None or corrected is None or raw == 0:
        return None
    return round(eur - eur * corrected / raw, 4)


def indicative_eur_price_based(
    row: Mapping[str, Any], mean_price_eur_per_kwh: Any
) -> float | None:
    """Price-weighted euro saving of the corrected base series for one day.

    Independent of the regret split: ``(raw_abs_err - corrected_abs_err) *
    mean import price``. A kWh error times a daily mean price ignores when in
    the day the error fell, so it is a rough indicator. None when the shadow
    row fields or the price are missing.
    """
    price = _number(mean_price_eur_per_kwh)
    errors = day_errors(row) if isinstance(row, Mapping) else None
    if price is None or errors is None:
        return None
    return round((errors[0] - errors[1]) * price, 4)


QUARTER_PRICED_MIN = 0.9
QUARTERS_PER_DAY = 96


def _per_quarter_saving(
    row: Mapping[str, Any], buy_prices: Any
) -> tuple[float | None, int]:
    """(saving, quarters priced) of one day; saving None when not priceable."""
    try:
        pairs = row.get("base_quarters")
        idx = row.get("base_quarter_idx")
        factor = _number(row.get("ratio_factor"))
        if (
            row.get("n_expected") != QUARTERS_PER_DAY
            or not isinstance(pairs, list)
            or not isinstance(idx, list)
            or len(idx) != len(pairs)
            or not pairs
            or factor is None
            or not isinstance(buy_prices, (list, tuple))
            or len(buy_prices) != QUARTERS_PER_DAY
        ):
            return None, 0
        total = 0.0
        priced = 0
        for pair, i in zip(pairs, idx, strict=True):
            if isinstance(i, bool) or not isinstance(i, int):
                continue
            if not 0 <= i < QUARTERS_PER_DAY:
                continue
            price = _number(buy_prices[i])
            lp_base = _number(pair[0]) if len(pair) == 2 else None
            actual = _number(pair[1]) if len(pair) == 2 else None
            if price is None or lp_base is None or actual is None:
                continue
            total += (abs(lp_base - actual) - abs(factor * lp_base - actual)) * price
            priced += 1
        if priced < QUARTER_PRICED_MIN * QUARTERS_PER_DAY:
            return None, priced
        return round(total, 4), priced
    except Exception:
        return None, 0


def indicative_eur_per_quarter(
    row: Mapping[str, Any], buy_prices: Sequence[Any]
) -> float | None:
    """Per-quarter-priced euro saving of the ratio shadow for one 96-quarter day.

    ``row`` carries ``base_quarters`` ([lp_base, actual] pairs),
    ``base_quarter_idx`` (local-day quarter index per pair), ``ratio_factor``
    and ``n_expected``. Saving = sum of ``(|lp - actual| - |factor * lp -
    actual|) * price[idx]``; quarters without a finite price are skipped and
    below 90 % priced (or on a DST day, or without indices) the day is None.
    """
    return _per_quarter_saving(row, buy_prices)[0]


def _alignment_fields(
    alignment_by_day: Mapping[str, Mapping[str, Any]] | None, day: str
) -> dict[str, Any]:
    src = (alignment_by_day or {}).get(day)
    if not isinstance(src, Mapping):
        return {}
    return {
        k: src[k]
        for k in ("base_quarters", "base_quarter_idx", "n_expected")
        if k in src
    }


def indicative_eur_block(
    rows: Iterable[Mapping[str, Any]],
    window_days: Sequence[str],
    forecast_load_eur: Mapping[str, Any] | None,
    mean_price_by_day: Mapping[str, Any] | None = None,
    buy_prices_by_day: Mapping[str, Any] | None = None,
    alignment_by_day: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Per-window-day indicative euro effect; read-only, never raises.

    With ``mean_price_by_day`` every day also carries the price-based figure
    (``mean_price_eur_per_kwh``, ``saving_eur_price_based``) and the block its
    total; without it the output is unchanged. With ``buy_prices_by_day`` and
    ``alignment_by_day`` (the closed-day alignment rows) every day also carries
    ``saving_eur_per_quarter`` and ``quarters_priced``, and the block the
    window total and an annualised figure (total / priced days * 365).
    """
    by_day: dict[str, Mapping[str, Any]] = {}
    try:
        for row in rows:
            if isinstance(row, Mapping) and isinstance(row.get("day"), str):
                by_day[row["day"]] = row
    except Exception:
        by_day = {}
    eur_map = forecast_load_eur if isinstance(forecast_load_eur, Mapping) else {}
    days: list[dict[str, Any]] = []
    for day in window_days:
        eur = _number(eur_map.get(day))
        errors = day_errors(by_day[day]) if day in by_day else None
        saving = indicative_eur(eur, *errors) if errors is not None else None
        entry: dict[str, Any] = {
            "day": day,
            "forecast_load_eur": eur if saving is not None else None,
            "saving_eur": saving,
        }
        if mean_price_by_day is not None:
            price = _number(mean_price_by_day.get(day))
            entry["mean_price_eur_per_kwh"] = price
            entry["saving_eur_price_based"] = (
                indicative_eur_price_based(by_day[day], price)
                if day in by_day
                else None
            )
        if buy_prices_by_day is not None:
            merged = (
                {**by_day[day], **_alignment_fields(alignment_by_day, day)}
                if day in by_day
                else None
            )
            saving_q, n_priced = (
                _per_quarter_saving(merged, buy_prices_by_day.get(day))
                if merged is not None
                else (None, 0)
            )
            entry["saving_eur_per_quarter"] = saving_q
            entry["quarters_priced"] = n_priced
        days.append(entry)
    savings = [d["saving_eur"] for d in days if d["saving_eur"] is not None]
    out: dict[str, Any] = {
        "label": "indicative, apportioned",
        "days": days,
        "total_saving_eur": round(sum(savings), 4) if savings else None,
    }
    if mean_price_by_day is not None:
        priced = [
            d["saving_eur_price_based"]
            for d in days
            if d["saving_eur_price_based"] is not None
        ]
        out["price_based_label"] = "indicative, price-weighted"
        out["total_saving_eur_price_based"] = round(sum(priced), 4) if priced else None
    if buy_prices_by_day is not None:
        per_q = [
            d["saving_eur_per_quarter"]
            for d in days
            if d["saving_eur_per_quarter"] is not None
        ]
        total_q = round(sum(per_q), 4) if per_q else None
        out["per_quarter_label"] = "indicative"
        out["total_saving_eur_per_quarter"] = total_q
        out["annualised_eur_per_quarter"] = (
            round(total_q / len(per_q) * 365, 2) if per_q else None
        )
    return out
