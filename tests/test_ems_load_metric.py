"""Leading load-forecast metric: pure builder (invented values only)."""

from __future__ import annotations

import copy
from datetime import date, timedelta

from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
    LOAD_CHAMPION_ID,
    ErrorTrend,
)
from custom_components.alpha_ems_manager.ems.forecast.load_metric import (
    DOUBLE_COUNT_TOLERANCE,
    LOAD_METRIC_MIN_DAYS,
    build_load_forecast_metric,
    double_count_verdict,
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


def _rows(*ratios):
    return [{"lp_over_actual_plus_addback": r} for r in ratios]


def test_double_count_empty_is_unknown_with_null_ratios() -> None:
    out = double_count_verdict([])
    assert (out["verdict"], out["reason"]) == ("unknown", "insufficient_days")
    assert (out["days_requested"], out["days_valid"]) == (0, 0)
    assert out["ratio_mean"] is None and out["ratio_median"] is None


def test_double_count_none_ratios_are_not_counted() -> None:
    out = double_count_verdict(_rows(1.0, 1.0, None, None))
    assert (out["days_requested"], out["days_valid"]) == (4, 2)
    assert (out["verdict"], out["reason"]) == ("unknown", "insufficient_days")
    assert out["ratio_median"] is None


def test_double_count_inside_tolerance_is_consistent() -> None:
    out = double_count_verdict(_rows(0.97, 1.02, 1.04, None))
    assert out["verdict"] == "consistent"
    assert out["days_valid"] == 3
    assert out["ratio_median"] == 1.02
    assert out["tolerance"] == {"centre": 1.0, "plus_minus": DOUBLE_COUNT_TOLERANCE}


def test_double_count_outside_tolerance_is_suspect() -> None:
    assert double_count_verdict(_rows(1.4, 1.5, 1.45))["verdict"] == "suspect"
    assert double_count_verdict(_rows(0.7, 0.8, 0.75))["verdict"] == "suspect"


def test_double_count_tolerance_edge_is_inside() -> None:
    assert double_count_verdict(_rows(1.0, 1.04, 1.04))["verdict"] == "consistent"
    assert double_count_verdict(_rows(1.2, 1.2, 1.2), tolerance=0.25)["verdict"] == (
        "consistent"
    )


def test_double_count_one_outlier_does_not_flip_the_verdict() -> None:
    out = double_count_verdict(_rows(1.01, 0.99, 1.0, 3.0, 1.02))
    assert out["verdict"] == "consistent"
    assert out["ratio_mean"] > 1.05  # the mean alone would have said suspect


def test_double_count_ignores_junk_rows() -> None:
    out = double_count_verdict([{"lp_over_actual_plus_addback": "x"}, {}, None])
    assert out["days_valid"] == 0 and out["verdict"] == "unknown"


def test_min_quarters_scale_with_the_day_length() -> None:
    from custom_components.alpha_ems_manager.ems.forecast.load_metric import (
        min_quarters_for_day,
    )

    assert [min_quarters_for_day(n) for n in (92, 96, 100)] == [85, 88, 92]
