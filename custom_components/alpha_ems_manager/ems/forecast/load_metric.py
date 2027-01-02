"""One leading load-forecast metric with honest 7, 14 and 30 day windows.

Read-only and pure: it only reads the champion error trend (system A, base
load: bias and quarters) and the forecast-history day summaries (system B,
house load without EV: WAPE) and returns a diagnostics block. Nothing is
stored and nothing feeds a control decision.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime, timedelta, tzinfo
from math import isfinite
from statistics import median
from typing import Any

from ...ems_history import ISSUED_CAP
from ...metrics import window_from_summaries
from .error_trend import (
    LOAD_CHAMPION_IMMATURE_ID,
    LOAD_CHAMPION_MATURE_ID,
    ErrorTrend,
)

LOAD_METRIC_WINDOWS = (7, 14, 30)
#: Fewest complete days a window needs before it reports a figure.
LOAD_METRIC_MIN_DAYS = 3

#: Centre of the band in which the LP load equals actual base load plus the
#: add-back. It comes from the research report, not from a proven physical
#: bound, so it stays a named constant that can be tuned.
DOUBLE_COUNT_RATIO_CENTRE = 1.0
#: Half-width of that band (1.0 +/- 0.05).
DOUBLE_COUNT_TOLERANCE = 0.05
#: Fewest days with a ratio before the double-count check gives a verdict.
DOUBLE_COUNT_MIN_DAYS = 3
#: Airco counts as contained in the learned base from this share of the EV-only base.
AIRCO_IN_BASE_MIN_SHARE = 0.05
AIRCO_IN_BASE_MIN_DAYS = DOUBLE_COUNT_MIN_DAYS
#: Reasons a closed day gives no ratio (ties resolve in this order).
REJECTED_DETAIL_CAP = 7
REJECTION_DETAIL_KEYS = (
    "quarters_planned",
    "quarters_actual",
    "quarters_overlap",
    "needed",
    "n_expected",
)
REJECTION_REASONS = (
    "no_actual",
    "no_plan",
    "immature_addback",
    "non_positive_denominator",
)
#: Fewest quarters, on a 96-quarter day, that LP and realised load must both
#: cover before an alignment day counts (a restart gap may drop the rest).
ALIGNMENT_MIN_COVERAGE_QUARTERS = 88
#: The same bound with ``tolerate_role_gaps`` on: 75 percent of a 96-quarter
#: day. Plan and actual are summed over the same quarters, so the ratio stays fair.
TOLERANT_ALIGNMENT_MIN_COVERAGE_QUARTERS = 72
_ALIGNMENT_REFERENCE_QUARTERS = 96


def min_quarters_for_day(full: int, tolerant: bool = False) -> int:
    """Fewest covered quarters for a day of ``full`` quarters (92/96/100)."""
    base = (
        TOLERANT_ALIGNMENT_MIN_COVERAGE_QUARTERS
        if tolerant
        else ALIGNMENT_MIN_COVERAGE_QUARTERS
    )
    needed = -(-full * base // _ALIGNMENT_REFERENCE_QUARTERS)
    return max(1, min(full, needed))


LEADING_BASIS = "base_load"
BASIS_DEFINITION = (
    "house load minus EV minus classified flex roles; this is the series the "
    "LP and the bias correction use. Only quarters whose load-learner bucket "
    "was mature when scored count; immature quarters are skipped and reported "
    "as skipped_immature_quarters. House load and grid import are context "
    "only and are not measured here"
)
WAPE_BASIS = "house_load_without_ev"


#: Stable name of the one canonical load-forecast bias (and WAPE) definition.
LOAD_BIAS_DEFINITION_NAME = "house_load_without_ev_pooled"
LOAD_BIAS_DEFINITION_TEXT = (
    "bias_pct = 100 x (predicted - actual) / actual, pooled over the summed kWh "
    "of the closed forecast-history days in the window (sign: predicted minus "
    "actual, positive means over-forecast). Compared series: house load "
    "without EV. The fixed boiler add-on is INSIDE the compared forecast (the "
    "base profile excludes the boiler and the add-on is added on top once) and "
    "the measured house load includes the boiler, so both sides hold it. "
    "base_load_bias_pct is a different basis (champion error trend, base load) "
    "and is reported next to it, not as the bias"
)


def window_stats(rows: list[dict[str, object]]) -> tuple[int, float | None]:
    """Compared days and WAPE percent of the usable summary rows."""
    window = window_from_summaries(rows)
    return window.days_compared, window.wape_percent


def pooled_bias_pct(rows: list[dict[str, object]]) -> float | None:
    """100 x (predicted - actual) / actual over usable summary rows."""
    window = window_from_summaries(rows)
    actual = window.actual_kwh
    if not window.days_compared or actual is None or actual <= 0:
        return None
    return 100.0 * ((window.predicted_kwh or 0.0) - actual) / actual


def _window(
    days_a: Mapping[date, tuple[int, float]],
    pooled: Mapping[date, tuple[float, float]],
    history: Mapping[date, Mapping[str, Any]],
    today: date,
    span: int,
    immature: Mapping[date, int] | None = None,
) -> dict[str, Any]:
    immature = immature or {}
    in_window = [
        d for d in {*days_a, *immature} if today - timedelta(days=span) <= d < today
    ]
    closed = [d for d in days_a if d in in_window]
    quarters = sum(days_a[d][0] for d in closed)
    out: dict[str, Any] = {
        "days": len(in_window),
        "quarters": quarters,
        "skipped_immature_quarters": sum(immature.get(d, 0) for d in in_window),
        "bias_pct": None,
        "base_load_bias_pct": None,
        "wape_pct": None,
        "wape_basis": WAPE_BASIS,
        "status": "unknown",
        "reason": "insufficient_days",
    }
    if len(in_window) < LOAD_METRIC_MIN_DAYS:
        return out
    if quarters <= 0:
        if out["skipped_immature_quarters"] > 0:
            out["reason"] = "no_mature_quarters"
        return out
    if len(closed) < LOAD_METRIC_MIN_DAYS:
        return out
    usable = [d for d in closed if d in pooled]
    actual_sum = sum(pooled[d][1] for d in usable)
    if len(usable) >= LOAD_METRIC_MIN_DAYS and actual_sum > 0:
        # Pooled: sum predicted / sum measured, so a low-load day weighs less.
        predicted_sum = sum(pooled[d][0] for d in usable)
        out["base_load_bias_pct"] = round(
            100.0 * (predicted_sum - actual_sum) / actual_sum, 2
        )
    else:
        # Days stored without an actual sum: quarter-weighted mean of days.
        out["base_load_bias_pct"] = round(
            sum(days_a[d][0] * days_a[d][1] for d in closed) / quarters, 2
        )
    rows = [
        history[d]
        for d in sorted(history)
        if today - timedelta(days=span) <= d < today and history[d]
    ]
    wape = window_from_summaries(rows)
    if wape.days_compared < LOAD_METRIC_MIN_DAYS:
        out["reason"] = "wape_insufficient_days"
    elif wape.wape_percent is None:
        out["reason"] = "wape_zero_actual"
    else:
        out["wape_pct"] = round(wape.wape_percent, 2)
        bias = pooled_bias_pct(rows)
        out["bias_pct"] = None if bias is None else round(bias, 2)
        out["status"] = "known"
        out["reason"] = None
    return out


def _cross_check(
    days_a: Mapping[date, tuple[int, float]],
    history: Mapping[date, Mapping[str, Any]],
    today: date,
) -> dict[str, Any]:
    start = today - timedelta(days=max(LOAD_METRIC_WINDOWS))
    overlap: list[date] = []
    rows: list[dict[str, object]] = []
    for d in sorted(days_a):
        if not start <= d < today or not history.get(d):
            continue
        if window_from_summaries([history[d]]).days_compared:
            overlap.append(d)
            rows.append(history[d])
    out: dict[str, Any] = {
        "compares": "base_load_bias_pct vs bias_pct",
        "basis_differs": True,
        "note": (
            "system A is base load, system B is house load without EV: a "
            "non-zero delta is expected and is not an error"
        ),
        "overlap_days": len(overlap),
        "delta_pp": None,
        "status": "unknown",
        "reason": "no_overlap",
    }
    if not overlap:
        return out
    b_bias = pooled_bias_pct(rows)
    if b_bias is None:
        out["reason"] = "wape_zero_actual"
        return out
    quarters = sum(days_a[d][0] for d in overlap)
    a_bias = sum(days_a[d][0] * days_a[d][1] for d in overlap) / quarters
    out.update(
        delta_pp=round(a_bias - b_bias, 2),
        a_bias_pct=round(a_bias, 2),
        b_bias_pct=round(b_bias, 2),
        status="known",
        reason=None,
    )
    return out


def build_load_forecast_metric(
    trend: ErrorTrend | None,
    history_days: Mapping[date, Mapping[str, Any]],
    today: date,
) -> dict[str, Any]:
    """The ``load_forecast_metric`` diagnostics block (closed days only)."""
    days_a: dict[date, tuple[int, float]] = {}
    if trend is not None:
        days_a = {
            d: (n, bias)
            for d, n, bias in trend.day_biases("load", LOAD_CHAMPION_MATURE_ID)
        }
    immature: dict[date, int] = {}
    if trend is not None:
        immature = {
            d: n for d, n, *_ in trend.day_errors("load", LOAD_CHAMPION_IMMATURE_ID)
        }
    pooled: dict[date, tuple[float, float]] = {}
    if trend is not None:
        for day, n, _abs, bias, actual, actual_n in trend.day_errors(
            "load", LOAD_CHAMPION_MATURE_ID
        ):
            if bias is not None and actual_n == n and actual > 0:
                pooled[day] = (actual * (1.0 + bias / 100.0), actual)
    return {
        "definition": LOAD_BIAS_DEFINITION_NAME,
        "definition_text": LOAD_BIAS_DEFINITION_TEXT,
        "leading_basis": LEADING_BASIS,
        "basis_definition": BASIS_DEFINITION,
        "min_days": LOAD_METRIC_MIN_DAYS,
        "skipped_immature_quarters": sum(n for d, n in immature.items() if d < today),
        "windows": {
            str(span): _window(days_a, pooled, history_days, today, span, immature)
            for span in LOAD_METRIC_WINDOWS
        },
        "cross_check": _cross_check(days_a, history_days, today),
    }


def airco_in_base_verdict(block: Mapping[str, Any] | None) -> dict[str, Any]:
    """Is airco energy inside the learned (EV-only) base? A named share rule.

    The house meter feeding the base includes the measured airco, so with at
    least ``AIRCO_IN_BASE_MIN_DAYS`` valid days and an airco share of the
    EV-only base of ``AIRCO_IN_BASE_MIN_SHARE`` or more the verdict is
    ``in_base``, below it ``not_in_base``. Pure and read-only.
    """
    out: dict[str, Any] = {
        "verdict": "unknown",
        "reason": "no_airco_data",
        "share": None,
        "days_valid": 0,
        "days_needed": AIRCO_IN_BASE_MIN_DAYS,
        "min_share": AIRCO_IN_BASE_MIN_SHARE,
    }
    if not isinstance(block, Mapping):
        return out
    valid = block.get("days_valid")
    valid = valid if isinstance(valid, int) and not isinstance(valid, bool) else 0
    out["days_valid"] = valid
    if block.get("reason") == "no_airco_role":
        out["reason"] = "no_airco_role"
        return out
    out["reason"] = "insufficient_days"
    base = _num(block.get("mean_kwh_per_day_ev_only"))
    airco = _num(block.get("airco_kwh_per_day_mean"))
    if valid < AIRCO_IN_BASE_MIN_DAYS or base is None or airco is None or base <= 0:
        return out
    share = airco / base
    out["share"] = round(share, 4)
    if share >= AIRCO_IN_BASE_MIN_SHARE:
        out["verdict"], out["reason"] = "in_base", "airco_in_base"
    else:
        out["verdict"], out["reason"] = "not_in_base", "airco_not_in_base"
    return out


def double_count_verdict(
    rows: Iterable[Mapping[str, Any]],
    tolerance: float = DOUBLE_COUNT_TOLERANCE,
    min_days: int = DOUBLE_COUNT_MIN_DAYS,
    rejections: Iterable[Mapping[str, Any]] | None = None,
    airco_block: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Summarise ``lp_over_actual_plus_addback`` of the alignment rows.

    The verdict states a measurement only, never a cause: ``suspect`` means the
    median ratio lies outside ``1.0 +/- tolerance``. Rows without a usable
    ratio do not count. The mean is reported but the verdict uses the median,
    so one outlier day cannot flip it. Pure and read-only.

    ``rejections`` (closed days without a usable ratio, one ``reason`` each)
    only fill ``rejections`` and ``dominant_rejection``. With 1 to
    ``min_days - 1`` valid days ``provisional_verdict`` gives the same median
    reading, labelled provisional; ``verdict`` and ``reason`` never change.

    ``airco_block`` (``learned_base_airco_shadow``) fills the nested
    ``airco_in_base`` verdict, see :func:`airco_in_base_verdict`.
    """
    counts = dict.fromkeys(REJECTION_REASONS, 0)
    for item in rejections or ():
        reason = item.get("reason") if hasattr(item, "get") else None
        if reason in counts:
            counts[reason] += 1
    detail: list[dict[str, Any]] = []
    for item in rejections or ():
        if hasattr(item, "get") and item.get("reason") in counts:
            entry = {"day": item.get("day"), "reason": item.get("reason")}
            for key in REJECTION_DETAIL_KEYS:
                if key in item:
                    entry[key] = item[key]
            detail.append(entry)
    listed = list(rows)
    ratios: list[float] = []
    for row in listed:
        value = row.get("lp_over_actual_plus_addback") if hasattr(row, "get") else None
        if (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and isfinite(value)
        ):
            ratios.append(float(value))
    out: dict[str, Any] = {
        "days_requested": len(listed),
        "days_valid": len(ratios),
        "ratio_mean": None,
        "ratio_median": None,
        "tolerance": {"centre": DOUBLE_COUNT_RATIO_CENTRE, "plus_minus": tolerance},
        "days_needed": min_days,
        "rejections": counts,
        "rejected_detail": detail[-REJECTED_DETAIL_CAP:],
        "dominant_rejection": (
            max(counts, key=counts.__getitem__) if any(counts.values()) else None
        ),
        "provisional_verdict": None,
        "verdict": "unknown",
        "reason": "insufficient_days",
        "airco_in_base": airco_in_base_verdict(airco_block),
    }
    if ratios and len(ratios) < max(1, min_days):
        out["provisional_verdict"] = (
            "suspect"
            if abs(median(ratios) - DOUBLE_COUNT_RATIO_CENTRE) > tolerance
            else "consistent"
        )
    if len(ratios) < max(1, min_days):
        return out
    mid = median(ratios)
    out["ratio_mean"] = round(sum(ratios) / len(ratios), 4)
    out["ratio_median"] = round(mid, 4)
    if abs(mid - DOUBLE_COUNT_RATIO_CENTRE) > tolerance:
        out["verdict"] = "suspect"
        out["reason"] = "median_ratio_outside_tolerance"
    else:
        out["verdict"] = "consistent"
        out["reason"] = "median_ratio_within_tolerance"
    return out


#: Retention of the per-quarter series: the in-memory champion store.
GAP_RETENTION = "in_memory_capped"


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if isfinite(value) else None


SHADOW_MAX_ROWS = 7

#: Quarters (6 h) from which ``since_install`` reports ``ok``.
SINCE_INSTALL_MIN_QUARTERS = 24

#: Fixed local date (year, month, day) from which ``since_install`` counts; the
#: holidays before it distort consumption.
SINCE_INSTALL_START_LOCAL = (2027, 1, 2)


def since_install_start(tz: tzinfo) -> datetime:
    """Start of the since-install window: 00:00 local on the fixed date, in UTC."""
    return datetime(*SINCE_INSTALL_START_LOCAL, tzinfo=tz).astimezone(UTC)


def build_since_install(
    rows: Mapping[Any, tuple[float, float]] | None,
    installed_version: str | None,
    started_at: Any,
) -> dict[str, Any]:
    """Champion figures of the quarters issued at or after ``started_at``.

    ``rows`` maps a quarter start (UTC) to ``(champion, actual_base)``.
    """
    out: dict[str, Any] = {
        "installed_version": installed_version,
        "started_at": None,
        "quarters": None,
        "bias_pct": None,
        "mae_kwh": None,
        "mae_pct_of_mean": None,
        "status": "unknown",
    }
    if not isinstance(started_at, datetime):
        return out
    out["started_at"] = started_at.isoformat()
    pairs = []
    for start, pair in (rows or {}).items():
        try:
            if start < started_at:
                continue
            champion, actual = _num(pair[0]), _num(pair[1])
        except (TypeError, IndexError, KeyError):
            continue
        if champion is not None and actual is not None:
            pairs.append((champion, actual))
    n = len(pairs)
    out["quarters"] = n
    out["status"] = "ok" if n >= SINCE_INSTALL_MIN_QUARTERS else "insufficient"
    if n:
        actual_sum = sum(a for _, a in pairs)
        mae = sum(abs(c - a) for c, a in pairs) / n
        out["mae_kwh"] = round(mae, 4)
        if actual_sum > 0:
            out["bias_pct"] = round(
                100 * (sum(c for c, _ in pairs) - actual_sum) / actual_sum, 2
            )
            out["mae_pct_of_mean"] = round(100 * mae / (actual_sum / n), 2)
    return out


def _series_figures(pairs: list[tuple[float, float]]) -> dict[str, Any]:
    """``days``, pooled ``bias_pct`` and ``mae_kwh_per_day`` of (forecast, actual)."""
    actual = sum(a for _, a in pairs)
    error = sum(f - a for f, a in pairs)
    return {
        "days": len(pairs),
        "bias_pct": round(100 * error / actual, 2) if pairs and actual > 0 else None,
        "mae_kwh_per_day": (
            round(sum(abs(f - a) for f, a in pairs) / len(pairs), 4) if pairs else None
        ),
    }


def build_shadow_base_native(
    alignment_rows: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """Base-load-native shadow series against the champion (observe-only).

    Uses at most the last ``SHADOW_MAX_ROWS`` alignment rows that carry a shadow
    value; the champion's figures come from the same rows (where it has one).
    """
    rows = []
    for row in alignment_rows:
        shadow = _num(row.get("shadow_base_native_kwh"))
        actual = _num(row.get("actual_base_kwh"))
        if shadow is not None and actual is not None:
            rows.append((shadow, actual, _num(row.get("champion_kwh"))))
    rows = rows[-SHADOW_MAX_ROWS:]
    out = _series_figures([(s, a) for s, a, _ in rows])
    out["champion"] = _series_figures([(c, a) for _, a, c in rows if c is not None])
    return out


def build_gap_breakdown(
    alignment_rows: Iterable[Mapping[str, Any]],
    champion: Mapping[Any, float],
    legacy: Mapping[Any, float],
    learner_stats: Mapping[str, int] | None,
    house_bias_pct: float | None = None,
) -> dict[str, Any]:
    """Gap between champion, legacy total and actual base load (observe-only).

    Pure: reads copies of its inputs. ``per_quarter`` holds the quarters still
    in memory; actuals exist only per day, in the alignment rows.
    """
    per_quarter = [
        {
            "quarter_utc": key.isoformat() if hasattr(key, "isoformat") else str(key),
            "champion_kwh": round(float(champion[key]), 4) if key in champion else None,
            "legacy_total_kwh": round(float(legacy[key]), 4) if key in legacy else None,
        }
        for key in sorted(set(champion) | set(legacy), key=str)
    ]
    per_day: list[dict[str, Any]] = []
    skipped_total = 0
    biases: list[float] = []
    for row in alignment_rows:
        expected, seen = _num(row.get("n_expected")), _num(row.get("n_quarters"))
        skipped = (
            int(expected - seen) if expected is not None and seen is not None else None
        )
        skipped_total += skipped or 0
        bias = _num(row.get("bias_pct"))
        if bias is not None:
            biases.append(bias)
        per_day.append(
            {
                "day": row.get("day"),
                "champion_kwh": row.get("champion_kwh"),
                "lp_load_kwh": row.get("lp_load_kwh"),
                "addback_kwh": row.get("addback_kwh"),
                "actual_base_kwh": row.get("actual_base_kwh"),
                "bias_pct": row.get("bias_pct"),
                "quarters_skipped": skipped,
            }
        )
    delta = None
    house = _num(house_bias_pct)
    if biases and house is not None:
        delta = round(sum(biases) / len(biases) - house, 2)
    return {
        "retention": GAP_RETENTION,
        "retention_cap_quarters": ISSUED_CAP,
        "per_quarter": per_quarter,
        "per_day": per_day,
        "counters": {
            **dict(learner_stats or {}),
            "quarters_skipped_total": skipped_total,
        },
        "delta_pct_points": delta,
    }


#: Flexible roles taken out of both sides of the base-basis bias.
BASE_BASIS_ROLES = ("airco", "boiler")
#: Prior days whose same-quarter role energy gives the expected role energy.
BASE_BASIS_EXPECTATION_DAYS = 14

BASE_BASIS_TEXT = {
    "en": (
        "Load-forecast bias on the base-load basis: the airco and boiler "
        "energy is taken out of the measured side (measured role samples) and "
        "out of the forecast side (the mean of the same quarter over up to "
        f"{BASE_BASIS_EXPECTATION_DAYS} earlier days). Days without role "
        "samples are excluded and counted, never filled with zero. Reporting "
        "only; no forecast or plan uses it."
    ),
    "nl": (
        "Bias van de belastingvoorspelling op basislast-basis: de "
        "airco- en boilerenergie is van de gemeten kant afgehaald (gemeten "
        "rolmonsters) en van de voorspelde kant (het gemiddelde van hetzelfde "
        f"kwartier over maximaal {BASE_BASIS_EXPECTATION_DAYS} eerdere dagen). "
        "Dagen zonder rolmonsters worden uitgesloten en geteld, nooit met nul "
        "aangevuld. Alleen rapportage; geen voorspelling of plan gebruikt het."
    ),
}
INCLUDING_FLEXIBLE_TEXT = {
    "en": (
        "including flexible consumers: house load minus EV, with airco and "
        "boiler still inside both the forecast and the measured side"
    ),
    "nl": (
        "inclusief flexibele verbruikers: huislast min EV, met airco en "
        "boiler nog in zowel de voorspelde als de gemeten kant"
    ),
}


def _role_sample(record: Any, role: str, index: int) -> float | None:
    series = record.role_kwh.get(role)
    if series is None or not 0 <= index < len(series):
        return None
    return series[index]


def base_basis_bias(
    scored: Iterable[Any],
    records: Mapping[date, Any],
    already_subtracted: Iterable[str] = (),
) -> dict[str, Any]:
    """Bias with airco and boiler removed from forecast and measured side.

    ``scored`` are ``ScoredDay`` rows, ``records`` the learning ``DayRecord``
    by day. Measured side: actual minus the day's role samples. Forecast side:
    predicted minus the mean of that role's same quarter over earlier days
    that have a sample. A day is excluded (and counted) when it has no role
    series or no quarter keeps a sample on both sides; nothing is zero-filled.
    Roles the baseline already subtracts are not removed a second time.
    """
    skip = set(already_subtracted)
    roles = tuple(r for r in BASE_BASIS_ROLES if r not in skip)
    predicted_sum = actual_sum = 0.0
    used = excluded = 0
    for day in scored:
        record = records.get(day.target_day)
        day_roles = (
            tuple(r for r in roles if record is not None and record.role_kwh.get(r))
            if record is not None
            else ()
        )
        prior = [
            records[d]
            for d in sorted(records, reverse=True)
            if d < day.target_day
            and (day.target_day - d).days <= BASE_BASIS_EXPECTATION_DAYS
        ]
        pred = act = 0.0
        quarters = 0
        for index, predicted, actual, _ in day.scored:
            removed_actual = removed_pred = 0.0
            ok = bool(day_roles)
            for role in day_roles:
                sample = _role_sample(record, role, index)
                history = [
                    s
                    for s in (_role_sample(p, role, index) for p in prior)
                    if s is not None
                ]
                if sample is None or not history:
                    ok = False
                    break
                removed_actual += sample
                removed_pred += sum(history) / len(history)
            if not ok:
                continue
            pred += max(predicted - removed_pred, 0.0)
            act += max(actual - removed_actual, 0.0)
            quarters += 1
        if not quarters:
            excluded += 1
            continue
        used += 1
        predicted_sum += pred
        actual_sum += act
    bias = None
    if used and actual_sum > 0:
        bias = round(100.0 * (predicted_sum - actual_sum) / actual_sum, 2)
    return {
        "bias_pct": bias,
        "days_used": used,
        "days_excluded_no_role_samples": excluded,
        "roles": list(roles),
        "basis": BASE_BASIS_TEXT["en"],
        "explanation": dict(BASE_BASIS_TEXT),
    }
