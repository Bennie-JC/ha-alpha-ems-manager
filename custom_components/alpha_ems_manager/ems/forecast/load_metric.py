"""One leading load-forecast metric with honest 7, 14 and 30 day windows.

Read-only and pure: it only reads the champion error trend (system A, base
load: bias and quarters) and the forecast-history day summaries (system B,
house load without EV: WAPE) and returns a diagnostics block. Nothing is
stored and nothing feeds a control decision.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, timedelta
from typing import Any

from ...metrics import window_from_summaries
from .error_trend import LOAD_CHAMPION_ID, ErrorTrend

LOAD_METRIC_WINDOWS = (7, 14, 30)
#: Fewest complete days a window needs before it reports a figure.
LOAD_METRIC_MIN_DAYS = 3

LEADING_BASIS = "base_load"
BASIS_DEFINITION = (
    "house load minus EV minus classified flex roles; this is the series the "
    "LP and the bias correction use. House load and grid import are context "
    "only and are not measured here"
)
WAPE_BASIS = "house_load_without_ev"


def _bias_pooled(rows: list[dict[str, object]]) -> float | None:
    """100 x (predicted - actual) / actual over usable summary rows."""
    window = window_from_summaries(rows)
    actual = window.actual_kwh
    if not window.days_compared or actual is None or actual <= 0:
        return None
    return 100.0 * ((window.predicted_kwh or 0.0) - actual) / actual


def _window(
    days_a: Mapping[date, tuple[int, float]],
    history: Mapping[date, Mapping[str, Any]],
    today: date,
    span: int,
) -> dict[str, Any]:
    closed = [d for d in days_a if today - timedelta(days=span) <= d < today]
    quarters = sum(days_a[d][0] for d in closed)
    out: dict[str, Any] = {
        "days": len(closed),
        "quarters": quarters,
        "bias_pct": None,
        "wape_pct": None,
        "wape_basis": WAPE_BASIS,
        "status": "unknown",
        "reason": "insufficient_days",
    }
    if len(closed) < LOAD_METRIC_MIN_DAYS or quarters <= 0:
        return out
    out["bias_pct"] = round(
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
        "compares": "bias_pct",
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
    b_bias = _bias_pooled(rows)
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
            d: (n, bias) for d, n, bias in trend.day_biases("load", LOAD_CHAMPION_ID)
        }
    return {
        "leading_basis": LEADING_BASIS,
        "basis_definition": BASIS_DEFINITION,
        "min_days": LOAD_METRIC_MIN_DAYS,
        "windows": {
            str(span): _window(days_a, history_days, today, span)
            for span in LOAD_METRIC_WINDOWS
        },
        "cross_check": _cross_check(days_a, history_days, today),
    }
