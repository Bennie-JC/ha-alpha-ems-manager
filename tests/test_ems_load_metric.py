"""Leading load-forecast metric: pure builder (invented values only)."""

from __future__ import annotations

import copy
from datetime import date, timedelta

from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
    LOAD_CHAMPION_ID,
    ErrorTrend,
)
from custom_components.alpha_ems_manager.ems.forecast.load_metric import (
    LOAD_METRIC_MIN_DAYS,
    build_load_forecast_metric,
)
from custom_components.alpha_ems_manager.ems.forecast.score import ForecastScore

TODAY = date(2026, 3, 20)


def _day(offset: int) -> date:
    return TODAY - timedelta(days=offset)


def _trend(rows: dict[int, tuple[int, float]]) -> ErrorTrend:
    trend = ErrorTrend()
    for offset, (n, bias) in rows.items():
        trend.record(
            "load",
            LOAD_CHAMPION_ID,
            _day(offset),
            ForecastScore(1.0, bias, 0, 0, 0, 0, n),
        )
    return trend


def _row(pred: float, actual: float, abs_err: float, c: int = 96) -> dict:
    return {"c": c, "ps": pred, "as": actual, "ae": abs_err}


A_ROWS = {1: (96, 10.0), 2: (48, 4.0), 3: (96, -2.0), 0: (96, 50.0)}
B_ROWS = {
    _day(1): _row(11, 10, 2),
    _day(2): _row(9, 10, 1.5),
    _day(3): _row(21, 20, 3),
    TODAY: _row(100, 1, 99),
}


def test_full_history_values_and_today_excluded() -> None:
    block = build_load_forecast_metric(_trend(A_ROWS), B_ROWS, TODAY)
    assert block["leading_basis"] == "base_load"
    assert block["basis_definition"]
    assert set(block["windows"]) == {"7", "14", "30"}
    w = block["windows"]["7"]
    # (96*10 + 48*4 + 96*-2) / 240, today (50 %) excluded
    assert w["bias_pct"] == 4.0
    assert w["days"] == 3
    assert w["quarters"] == 240
    # 100 * (2 + 1.5 + 3) / (10 + 10 + 20), today excluded
    assert w["wape_pct"] == 16.25
    assert w["wape_basis"] == "house_load_without_ev"
    assert (w["status"], w["reason"]) == ("known", None)
    for key in ("7", "14", "30"):
        assert block["windows"][key]["bias_pct"] == 4.0


def test_two_day_history_is_unknown() -> None:
    assert LOAD_METRIC_MIN_DAYS == 3
    trend = _trend({1: (96, 10.0), 2: (96, 4.0)})
    block = build_load_forecast_metric(trend, {_day(1): _row(11, 10, 2)}, TODAY)
    w = block["windows"]["7"]
    assert w["status"] == "unknown"
    assert w["reason"] == "insufficient_days"
    assert w["bias_pct"] is None and w["wape_pct"] is None
    assert w["days"] == 2


def test_window_boundaries_use_closed_days_only() -> None:
    trend = _trend({1: (96, 10.0), 2: (96, 10.0), 3: (96, 10.0), 8: (96, 90.0)})
    block = build_load_forecast_metric(trend, {}, TODAY)
    assert block["windows"]["7"]["days"] == 3
    assert block["windows"]["14"]["days"] == 4


def test_zero_actual_sum_is_unknown_not_zero() -> None:
    history = {_day(i): _row(1, 0, 1) for i in (1, 2, 3)}
    block = build_load_forecast_metric(_trend(A_ROWS), history, TODAY)
    w = block["windows"]["7"]
    assert w["wape_pct"] is None
    assert w["status"] == "unknown"
    assert w["reason"] == "wape_zero_actual"
    assert block["cross_check"]["status"] == "unknown"
    assert block["cross_check"]["delta_pp"] is None


def test_empty_inputs() -> None:
    block = build_load_forecast_metric(None, {}, TODAY)
    assert all(w["status"] == "unknown" for w in block["windows"].values())
    assert block["cross_check"]["status"] == "unknown"
    assert block["cross_check"]["reason"] == "no_overlap"
    assert block["cross_check"]["overlap_days"] == 0
    assert block["cross_check"]["basis_differs"] is True


def test_cross_check_differs_by_basis_without_error_status() -> None:
    block = build_load_forecast_metric(_trend(A_ROWS), B_ROWS, TODAY)
    cc = block["cross_check"]
    assert cc["overlap_days"] == 3
    assert cc["basis_differs"] is True
    # A 4.0 %, B 100 * (41 - 40) / 40 = 2.5 %
    assert cc["delta_pp"] == 1.5
    assert cc["status"] == "known"
    assert "error" not in cc["status"]


def test_builder_is_read_only() -> None:
    trend = _trend(A_ROWS)
    before = copy.deepcopy(trend.to_dict())
    history = copy.deepcopy(B_ROWS)
    build_load_forecast_metric(trend, history, TODAY)
    assert trend.to_dict() == before
    assert history == B_ROWS
