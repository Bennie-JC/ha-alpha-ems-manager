"""Leading load-forecast metric: pure builder (invented values only)."""

from __future__ import annotations

import copy
from datetime import UTC, date, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
    LOAD_CHAMPION_MATURE_ID,
    ErrorTrend,
)
from custom_components.alpha_ems_manager.ems.forecast.load_metric import (
    DOUBLE_COUNT_TOLERANCE,
    LOAD_BIAS_DEFINITION_NAME,
    LOAD_BIAS_DEFINITION_TEXT,
    LOAD_METRIC_MIN_DAYS,
    SINCE_INSTALL_MIN_QUARTERS,
    build_load_forecast_metric,
    build_since_install,
    double_count_verdict,
    pooled_bias_pct,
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
            LOAD_CHAMPION_MATURE_ID,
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
    # (96*10 + 48*4 + 96*-2) / 240, today (50 %) excluded: system A
    assert w["base_load_bias_pct"] == 4.0
    # pooled house bias of the same rows as wape: 100 * (41 - 40) / 40
    assert w["bias_pct"] == 2.5
    assert w["bias_pct"] == round(
        pooled_bias_pct([B_ROWS[_day(i)] for i in (1, 2, 3)]), 2
    )
    assert w["days"] == 3
    assert w["quarters"] == 240
    # 100 * (2 + 1.5 + 3) / (10 + 10 + 20), today excluded
    assert w["wape_pct"] == 16.25
    assert w["wape_basis"] == "house_load_without_ev"
    assert (w["status"], w["reason"]) == ("known", None)
    for key in ("7", "14", "30"):
        assert block["windows"][key]["base_load_bias_pct"] == 4.0
        assert block["windows"][key]["bias_pct"] == 2.5


def test_definition_name_and_text_name_the_boiler_side() -> None:
    block = build_load_forecast_metric(_trend(A_ROWS), B_ROWS, TODAY)
    assert block["definition"] == LOAD_BIAS_DEFINITION_NAME
    assert block["definition_text"] == LOAD_BIAS_DEFINITION_TEXT
    assert "boiler add-on is INSIDE the compared forecast" in block["definition_text"]
    assert "predicted minus actual" in block["definition_text"]


def test_pooled_bias_pct_is_pooled_over_summed_kwh() -> None:
    assert pooled_bias_pct([_row(11, 10, 1), _row(9, 10, 1), _row(21, 20, 1)]) == 2.5
    assert pooled_bias_pct([]) is None
    assert pooled_bias_pct([_row(1, 0, 1)]) is None


def test_two_day_history_is_unknown() -> None:
    assert LOAD_METRIC_MIN_DAYS == 3
    trend = _trend({1: (96, 10.0), 2: (96, 4.0)})
    block = build_load_forecast_metric(trend, {_day(1): _row(11, 10, 2)}, TODAY)
    w = block["windows"]["7"]
    assert w["status"] == "unknown"
    assert w["reason"] == "insufficient_days"
    assert w["bias_pct"] is None and w["wape_pct"] is None
    assert w["base_load_bias_pct"] is None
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
    assert cc["compares"] == "base_load_bias_pct vs bias_pct"
    assert (cc["a_bias_pct"], cc["b_bias_pct"]) == (4.0, 2.5)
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
    assert [min_quarters_for_day(n, tolerant=True) for n in (92, 96, 100)] == [
        69,
        72,
        75,
    ]


def _gap_rows():
    return [
        {
            "day": "2030-01-01",
            "champion_kwh": 10.0,
            "lp_load_kwh": 12.0,
            "addback_kwh": 1.0,
            "actual_base_kwh": 8.0,
            "bias_pct": 50.0,
            "n_quarters": 90,
            "n_expected": 96,
        },
        {
            "day": "2030-01-02",
            "champion_kwh": None,
            "lp_load_kwh": 9.0,
            "addback_kwh": 0.0,
            "actual_base_kwh": 9.0,
            "bias_pct": 0.0,
            "n_quarters": 96,
            "n_expected": 96,
        },
    ]


def test_gap_breakdown_per_quarter_per_day_and_delta() -> None:
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems.forecast.load_metric import (
        build_gap_breakdown,
    )

    t0 = datetime(2030, 1, 1, tzinfo=UTC)
    champion = {t0 + timedelta(minutes=15 * i): 0.1 for i in range(250)}
    for key in list(champion)[:58]:  # emulate the store cap of 192
        del champion[key]
    legacy = dict.fromkeys(list(champion)[:10], 0.2)
    rows = _gap_rows()
    rows_before = copy.deepcopy(rows)
    out = build_gap_breakdown(rows, champion, legacy, {"buckets": 3}, 5.0)
    assert out["retention"] == "in_memory_capped"
    assert out["retention_cap_quarters"] == 192
    assert len(out["per_quarter"]) == 192
    assert out["per_quarter"][0]["legacy_total_kwh"] == 0.2
    assert out["per_quarter"][-1]["legacy_total_kwh"] is None
    assert [d["quarters_skipped"] for d in out["per_day"]] == [6, 0]
    assert out["per_day"][1]["champion_kwh"] is None
    assert out["counters"] == {"buckets": 3, "quarters_skipped_total": 6}
    assert out["delta_pct_points"] == 20.0  # mean 25.0 - 5.0
    assert rows == rows_before


def test_gap_breakdown_delta_is_none_when_a_side_is_missing() -> None:
    from custom_components.alpha_ems_manager.ems.forecast.load_metric import (
        build_gap_breakdown,
    )

    assert (
        build_gap_breakdown(_gap_rows(), {}, {}, None, None)["delta_pct_points"] is None
    )
    assert build_gap_breakdown([], {}, {}, None, 5.0)["delta_pct_points"] is None


def test_shadow_base_native_scores_shadow_and_champion_on_the_same_rows() -> None:
    from custom_components.alpha_ems_manager.ems.forecast.load_metric import (
        build_shadow_base_native,
    )

    rows = [
        {"actual_base_kwh": 10.0, "shadow_base_native_kwh": 11.0, "champion_kwh": 12.0},
        {"actual_base_kwh": 10.0, "shadow_base_native_kwh": 8.0, "champion_kwh": None},
        {"actual_base_kwh": 10.0, "shadow_base_native_kwh": None, "champion_kwh": 9.0},
    ]
    out = build_shadow_base_native(rows)
    assert out["days"] == 2
    assert out["bias_pct"] == -5.0  # (1 - 2) / 20
    assert out["mae_kwh_per_day"] == 1.5
    assert out["champion"] == {"days": 1, "bias_pct": 20.0, "mae_kwh_per_day": 2.0}


def test_shadow_base_native_uses_at_most_seven_rows_and_empty_is_none() -> None:
    from custom_components.alpha_ems_manager.ems.forecast.load_metric import (
        build_shadow_base_native,
    )

    rows = [
        {
            "actual_base_kwh": 10.0,
            "shadow_base_native_kwh": 10.0 + i,
            "champion_kwh": 10,
        }
        for i in range(10)
    ]
    assert build_shadow_base_native(rows)["days"] == 7
    empty = build_shadow_base_native([])
    assert empty["days"] == 0 and empty["bias_pct"] is None
    assert empty["mae_kwh_per_day"] is None


def _ratio_rows(*ratios):
    return [{"lp_over_actual_plus_addback": r} for r in ratios]


@pytest.mark.parametrize(
    ("ratios", "provisional", "verdict"),
    [
        ([], None, "unknown"),
        ([1.0], "consistent", "unknown"),
        ([1.4], "suspect", "unknown"),
        ([1.0, 1.5], "suspect", "unknown"),
        ([1.0, 1.01], "consistent", "unknown"),
        ([1.0, 1.0, 1.0], None, "consistent"),
        ([1.5, 1.5, 1.5], None, "suspect"),
    ],
)
def test_provisional_verdict_only_for_one_or_two_valid_days(
    ratios, provisional, verdict
) -> None:
    out = double_count_verdict(_ratio_rows(*ratios))
    assert out["provisional_verdict"] == provisional
    assert out["verdict"] == verdict
    assert out["days_needed"] == 3
    if verdict == "unknown":
        assert out["reason"] == "insufficient_days"


def test_rejections_are_counted_and_the_dominant_one_is_named() -> None:
    reasons = ["no_plan", "no_actual", "no_plan", "immature_addback"]
    out = double_count_verdict([], rejections=[{"reason": r} for r in reasons])
    assert out["rejections"] == {
        "no_actual": 1,
        "no_plan": 2,
        "immature_addback": 1,
        "non_positive_denominator": 0,
    }
    assert out["dominant_rejection"] == "no_plan"


def test_no_rejections_gives_all_zero_and_no_dominant() -> None:
    out = double_count_verdict([])
    assert set(out["rejections"]) == {
        "no_actual",
        "no_plan",
        "immature_addback",
        "non_positive_denominator",
    }
    assert not any(out["rejections"].values())
    assert out["dominant_rejection"] is None


def test_rejection_ties_resolve_in_the_documented_order() -> None:
    out = double_count_verdict(
        [],
        rejections=[
            {"reason": "non_positive_denominator"},
            {"reason": "immature_addback"},
            {"reason": "bogus"},
        ],
    )
    assert out["dominant_rejection"] == "immature_addback"


def _trend_actual(rows: dict[int, tuple[int, float, float]]) -> ErrorTrend:
    """``offset -> (n, bias_pct, actual_kwh)`` with the actual sum kept."""
    trend = ErrorTrend()
    for offset, (n, bias, actual) in rows.items():
        trend.record(
            "load",
            LOAD_CHAMPION_MATURE_ID,
            _day(offset),
            ForecastScore(1.0, bias, 0, 0, 0, 0, n, actual),
        )
    return trend


def test_window_base_load_bias_is_pooled_not_a_mean_of_day_percentages() -> None:
    # Low-load day with a huge percentage, two heavy days with small ones.
    trend = _trend_actual(
        {1: (96, 100.0, 2.0), 2: (96, 10.0, 20.0), 3: (96, 0.0, 20.0)}
    )
    w = build_load_forecast_metric(trend, {}, TODAY)["windows"]["7"]
    # predicted 4 + 22 + 20 = 46 against measured 42
    assert w["base_load_bias_pct"] == round(100 * (46 - 42) / 42, 2)
    # the old quarter-weighted mean would give (100 + 10 + 0) / 3
    assert w["base_load_bias_pct"] != round(110 / 3, 2)
    assert (w["days"], w["quarters"]) == (3, 288)


def test_plan_basis_base_load_bias_matches_the_true_plan_error_not_plus_60() -> None:
    # Champion on the base basis: true plan error about +21 % on every day.
    base = {1: 8.0, 2: 12.0, 3: 20.0, 4: 10.0}
    rows = {o: (96, 21.0, a) for o, a in base.items()}
    w = build_load_forecast_metric(_trend_actual(rows), {}, TODAY)["windows"]["7"]
    assert abs(w["base_load_bias_pct"] - 21.0) <= 2.0


def test_days_without_an_actual_sum_fall_back_to_the_weighted_mean() -> None:
    w = build_load_forecast_metric(_trend(A_ROWS), B_ROWS, TODAY)["windows"]["7"]
    assert w["base_load_bias_pct"] == 4.0


def _mature_trend(mature_days, immature_days):
    """Mature rows (offset -> (n, bias)) and immature rows (offset -> n)."""
    from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
        LOAD_CHAMPION_IMMATURE_ID,
    )

    trend = ErrorTrend()
    for offset, (n, bias) in mature_days.items():
        trend.record(
            "load",
            LOAD_CHAMPION_MATURE_ID,
            _day(offset),
            ForecastScore(1.0, bias, 0, 0, 100.0, 0, n),
        )
    for offset, n in immature_days.items():
        trend.record(
            "load",
            LOAD_CHAMPION_IMMATURE_ID,
            _day(offset),
            ForecastScore(1.0, 58.0, 0, 0, 100.0, 0, n),
        )
    return trend


def test_only_immature_quarters_give_null_with_no_mature_quarters_reason() -> None:
    trend = _mature_trend({}, dict.fromkeys(range(1, 8), 96))
    block = build_load_forecast_metric(trend, {}, TODAY)
    w = block["windows"]["7"]
    assert w["base_load_bias_pct"] is None
    assert w["reason"] == "no_mature_quarters"
    assert w["skipped_immature_quarters"] == 7 * 96
    assert block["skipped_immature_quarters"] == 7 * 96
    assert block["windows"]["30"]["skipped_immature_quarters"] == 7 * 96


def test_mixed_days_score_only_mature_quarters_and_count_the_skipped() -> None:
    trend = _mature_trend(
        {1: (60, 10.0), 2: (60, 10.0), 3: (60, 10.0)}, {1: 36, 2: 36, 3: 36, 9: 96}
    )
    block = build_load_forecast_metric(trend, {}, TODAY)
    w = block["windows"]["7"]
    assert w["base_load_bias_pct"] == 10.0
    assert w["quarters"] == 180
    assert w["skipped_immature_quarters"] == 108
    assert block["windows"]["14"]["skipped_immature_quarters"] == 108 + 96
    assert block["skipped_immature_quarters"] == 108 + 96


def test_days_without_any_maturity_record_stay_insufficient() -> None:
    block = build_load_forecast_metric(_trend({1: (96, 5.0)}), {}, TODAY)
    w = block["windows"]["7"]
    assert w["reason"] == "insufficient_days"
    assert w["skipped_immature_quarters"] == 0


def _airco_block(days: int, share: float | None, reason: str | None = None) -> dict:
    return {
        "days_valid": days,
        "mean_kwh_per_day_ev_only": 10.0,
        "airco_kwh_per_day_mean": None if share is None else 10.0 * share,
        "reason": reason,
    }


@pytest.mark.parametrize(
    ("block", "verdict", "reason"),
    [
        (_airco_block(3, 0.05), "in_base", "airco_in_base"),
        (_airco_block(5, 0.3), "in_base", "airco_in_base"),
        (_airco_block(3, 0.04), "not_in_base", "airco_not_in_base"),
        (_airco_block(2, 0.5), "unknown", "insufficient_days"),
        (_airco_block(0, None, "no_valid_days"), "unknown", "insufficient_days"),
        (_airco_block(0, None, "no_airco_role"), "unknown", "no_airco_role"),
        (None, "unknown", "no_airco_data"),
    ],
)
def test_airco_in_base_rule(block, verdict, reason) -> None:
    got = double_count_verdict([], airco_block=block)["airco_in_base"]
    assert (got["verdict"], got["reason"]) == (verdict, reason)
    assert got["days_needed"] == 3 and got["min_share"] == 0.05


def test_airco_in_base_reports_share_and_days() -> None:
    got = double_count_verdict([], airco_block=_airco_block(4, 0.2))["airco_in_base"]
    assert got["share"] == 0.2 and got["days_valid"] == 4


def test_without_airco_block_existing_keys_are_unchanged() -> None:
    rows = [{"lp_over_actual_plus_addback": 1.01} for _ in range(3)]
    plain = double_count_verdict(rows)
    with_block = double_count_verdict(rows, airco_block=_airco_block(3, 0.3))
    assert plain["airco_in_base"]["reason"] == "no_airco_data"
    for key in plain:
        if key != "airco_in_base":
            assert plain[key] == with_block[key]
    assert plain["verdict"] == "consistent" and plain["days_valid"] == 3


_T0 = datetime(2026, 3, 1, tzinfo=UTC)


def _since_rows(n, start=_T0, champion=0.30, actual=0.20):
    return {start + timedelta(minutes=15 * i): (champion, actual) for i in range(n)}


def test_since_install_keys_and_synthetic_figures():
    block = build_since_install(_since_rows(30), "1.2.3", _T0)
    assert set(block) == {
        "installed_version",
        "started_at",
        "quarters",
        "bias_pct",
        "mae_kwh",
        "mae_pct_of_mean",
        "status",
    }
    assert block["installed_version"] == "1.2.3"
    assert block["quarters"] == 30
    assert block["bias_pct"] == 50.0
    assert block["mae_kwh"] == 0.10
    assert block["mae_pct_of_mean"] == 50.0
    assert block["status"] == "ok"


def test_since_install_ignores_rows_before_started_at():
    rows = _since_rows(10, _T0 - timedelta(hours=3)) | _since_rows(30)
    assert build_since_install(rows, "v", _T0)["quarters"] == 30


def test_since_install_threshold():
    assert SINCE_INSTALL_MIN_QUARTERS == 24
    assert build_since_install(_since_rows(23), "v", _T0)["status"] == "insufficient"
    assert build_since_install(_since_rows(24), "v", _T0)["status"] == "ok"
    assert build_since_install(_since_rows(23), "v", _T0)["bias_pct"] == 50.0


def test_since_install_without_started_at_is_unknown():
    block = build_since_install(_since_rows(30), "v", None)
    assert block["status"] == "unknown"
    assert all(
        block[k] is None
        for k in ("started_at", "quarters", "bias_pct", "mae_kwh", "mae_pct_of_mean")
    )


def test_since_install_zero_actual_has_no_percentages():
    block = build_since_install(_since_rows(3, actual=0.0), "v", _T0)
    assert block["bias_pct"] is None and block["mae_pct_of_mean"] is None
    assert block["mae_kwh"] == 0.3


def test_since_install_start_is_local_midnight_as_utc():
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.ems.forecast.load_metric import (
        since_install_start,
    )

    ams = since_install_start(ZoneInfo("Europe/Amsterdam"))
    assert ams == datetime(2027, 1, 1, 23, 0, tzinfo=UTC)
    assert ams.isoformat() == "2027-01-01T23:00:00+00:00"
    ny = since_install_start(ZoneInfo("America/New_York"))
    assert ny == datetime(2027, 1, 2, 5, 0, tzinfo=UTC)
    assert ny != ams


def test_double_count_rejected_detail_is_capped_and_counts_unchanged() -> None:
    items = [
        {
            "day": f"2027-01-{d:02d}",
            "reason": "no_actual",
            "quarters_overlap": d,
            "needed": 72,
            "n_expected": 96,
        }
        for d in range(1, 10)
    ]
    items.insert(3, {"day": "2027-01-99", "reason": "bogus"})
    items.append({"day": "2026-12-31", "reason": "no_plan"})
    plain = double_count_verdict(
        [], rejections=[{"reason": i["reason"]} for i in items]
    )
    out = double_count_verdict([], rejections=items)
    detail = out["rejected_detail"]
    assert len(detail) == 7
    assert detail[-1] == {"day": "2026-12-31", "reason": "no_plan"}
    assert detail[-2]["quarters_overlap"] == 9
    assert all(d["reason"] != "bogus" for d in detail)
    for key in ("rejections", "dominant_rejection", "days_valid", "verdict", "reason"):
        assert out[key] == plain[key]
    assert double_count_verdict([])["rejected_detail"] == []
