"""Tests for the performance windows (pure builder and diagnostics wiring)."""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.diagnostics import (
    _performance_windows_block,
)
from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
    LOAD_CHAMPION_ID,
    LOAD_CHAMPION_MATURE_ID,
    PV_CORRECTION_ID,
    ErrorTrend,
)
from custom_components.alpha_ems_manager.ems.forecast.load_metric import (
    LOAD_BIAS_DEFINITION_NAME,
    build_load_forecast_metric,
    pooled_bias_pct,
)
from custom_components.alpha_ems_manager.ems.forecast.score import ForecastScore
from custom_components.alpha_ems_manager.ems.insight.day_history import (
    FinanceDay,
    encode_row,
)
from custom_components.alpha_ems_manager.ems.insight.day_history import (
    decode_row as decode_finance_row,
)
from custom_components.alpha_ems_manager.ems.insight.performance_windows import (
    build_performance_windows,
)
from custom_components.alpha_ems_manager.metrics import window_from_summaries

TODAY = date(2026, 6, 20)
FINANCE = {
    "regret_eur_per_day",
    "net_saving_after_wear_eur",
    "execution_regret_eur_per_day",
    "recurring_cause",
}
NEW = {
    "load_bias_pct",
    "load_wape_pct",
    "pv_bias_pct",
    "pv_wape_pct",
    "forecast_regret_share",
    "plan_execution_deviation",
}


def _row(age: int, **kw) -> FinanceDay:
    base = {
        "wear_rate_eur_per_dc_kwh": 0.031,
        "stored_value_rate_eur_kwh": 0.117,
        "efficiency_source": "measured",
        "wear_cpy_known": True,
        "missed_eur": 0.5,
        "missed_execution_eur": 0.1,
        "net_result_eur": 1.0,
        "wear_eur": 0.2,
    }
    base.update(kw)
    return FinanceDay(date=(TODAY - timedelta(days=age)).isoformat(), **base)


def _rows(n: int, **kw) -> list[FinanceDay]:
    return [_row(a, **kw) for a in range(1, n + 1)]


def test_days_built_from_real_settlement_shape_form_a_window() -> None:
    from custom_components.alpha_ems_manager.ems.insight.day_history import (
        build_day_row,
    )

    ev = {
        k: {"value": v, "label": "derived"}
        for k, v in {
            "realised_cost_eur": 2.0,
            "baseline_cost_eur": 3.0,
            "regret_eur": 0.5,
            "hindsight_cost_eur": 1.5,
        }.items()
    }
    real_shape = {
        "round_trip_percent": 88.0,
        "round_trip_source": "learned",
        "wear_eur_per_dc_kwh": 0.031,
        "wear_source": "option",
    }
    rows = [
        build_day_row(
            TODAY - timedelta(days=a),
            "1",
            assumptions=real_shape,
            evaluation=ev,
            no_battery_cost=2.0,
            no_battery_reason="",
            plan_cost=1.5,
            wear=0.2,
            cycles=0.8,
            wear_rate=0.031,
            wear_cpy_known=True,
            stored_value_rate_eur_kwh=0.117,
            conversion_loss_eur=0.5,
            cash_saving_eur=2.0,
            stored_value_eur=0.1,
            net_result_eur=1.9,
        )
        for a in (1, 2, 3)
    ]
    out = build_performance_windows(rows, TODAY)["7"]
    assert out["days_with_data"] >= 3
    assert out["kpis"]["regret_eur_per_day"]["value"] is not None


def test_empty_history_is_unknown_everywhere() -> None:
    out = build_performance_windows([], TODAY)
    assert set(out) == {"7", "14", "30"}
    for w in out.values():
        assert w["days_with_data"] == 0
        for k in w["kpis"].values():
            assert k["status"] == "unknown" and k["value"] is None and k["reason"]


def test_partial_history_only_short_window_known() -> None:
    out = build_performance_windows(_rows(2), TODAY)
    for size in ("7", "14", "30"):
        assert out[size]["days_with_data"] == 2
        for name, k in out[size]["kpis"].items():
            assert k["status"] == "unknown"
            assert k["value"] is None
            if name in FINANCE:
                assert k["reason"] == "insufficient_days"


def test_values_match_hand_computation() -> None:
    rows = [
        _row(1, missed_eur=1.0, missed_execution_eur=0.25, net_result_eur=2.0),
        _row(2, missed_eur=2.0, missed_execution_eur=0.5, net_result_eur=3.5),
        _row(3, missed_eur=4.5, missed_execution_eur=0.75, net_result_eur=-0.5),
    ]
    out = build_performance_windows(rows, TODAY)["7"]
    assert out["days_requested"] == 7
    assert out["days_with_data"] == 3 and out["excluded_days"] == 0
    k = out["kpis"]
    assert k["regret_eur_per_day"]["value"] == 2.5
    assert k["execution_regret_eur_per_day"]["value"] == 0.5
    assert k["net_saving_after_wear_eur"]["value"] == 5.0
    assert k["regret_eur_per_day"]["n_days"] == 3
    assert k["regret_eur_per_day"]["status"] == "known"
    assert k["regret_eur_per_day"]["reason"] is None


def test_today_is_never_used() -> None:
    out = build_performance_windows([_row(0), *_rows(2)], TODAY)["7"]
    assert out["days_with_data"] == 2


def test_window_sizes_limit_rows() -> None:
    out = build_performance_windows(_rows(30), TODAY)
    assert [out[s]["days_with_data"] for s in ("7", "14", "30")] == [7, 14, 30]


def test_mixed_assumptions_are_excluded_and_counted() -> None:
    rows = _rows(7)
    rows[1] = _row(2, wear_rate_eur_per_dc_kwh=0.05)
    rows[2] = _row(3, stored_value_rate_eur_kwh=0.2)
    rows[3] = _row(4, efficiency_source="default", missed_eur=100.0)
    rows[4] = _row(5, efficiency_source=None, missed_eur=100.0)
    rows[5] = _row(6, wear_cpy_known=False, missed_eur=100.0)
    out = build_performance_windows(rows, TODAY)["7"]
    assert out["days_with_data"] == 4
    assert out["excluded_days"] == 3
    assert out["kpis"]["regret_eur_per_day"]["value"] == 0.5


def test_daily_rates_may_differ_and_missing_rates_are_kept() -> None:
    rows = [
        _row(
            a,
            wear_rate_eur_per_dc_kwh=0.03 + a / 1000,
            stored_value_rate_eur_kwh=None if a == 3 else 0.1 + a / 100,
        )
        for a in range(1, 8)
    ]
    rows[4] = _row(5, wear_rate_eur_per_dc_kwh=None)
    w = build_performance_windows(rows, TODAY)["7"]
    assert w["days_with_data"] == 7 and w["excluded_days"] == 0
    assert w["kpis"]["regret_eur_per_day"]["status"] == "known"
    assert w["exclusion_causes"]["missing_stored_value_rate_eur_kwh"] == 1
    assert w["exclusion_causes"]["missing_wear_rate_eur_per_dc_kwh"] == 1
    assert w["reason_detail"] is None


def test_different_wear_basis_is_excluded_and_named() -> None:
    rows = _rows(2) + [_row(a, wear_cpy_known=False) for a in (3, 4, 5)]
    w = build_performance_windows(rows, TODAY)["7"]
    assert w["days_with_data"] == 2
    assert w["exclusion_causes"]["tuple_mismatch_days"] == 3
    assert w["reason_detail"] == "assumption_tuple_mismatch:wear_cpy_known"


def test_missing_wear_basis_is_excluded_and_counted() -> None:
    rows = [*_rows(4), _row(5, wear_cpy_known=None)]
    w = build_performance_windows(rows, TODAY)["7"]
    assert w["days_with_data"] == 4 and w["excluded_days"] == 1
    assert w["exclusion_causes"]["missing_wear_cpy_known"] == 1
    assert w["exclusion_causes"]["tuple_mismatch_days"] == 0


def test_reference_is_newest_day_with_all_three() -> None:
    rows = [_row(1, efficiency_source=None), *_rows(8)[1:]]
    rows[1] = _row(2, efficiency_source="learned")
    out = build_performance_windows(rows, TODAY)["7"]
    # day 2 is the reference; the others differ from it
    assert out["days_with_data"] == 1 and out["excluded_days"] == 6
    assert out["kpis"]["regret_eur_per_day"]["status"] == "unknown"


def test_missing_values_are_never_zero() -> None:
    rows = _rows(5)
    rows[0] = _row(1, missed_eur=None, net_result_eur=None)
    rows[1] = _row(2, missed_eur=None, wear_eur=None)
    k = build_performance_windows(rows, TODAY)["7"]["kpis"]
    assert k["regret_eur_per_day"]["n_days"] == 3
    assert k["regret_eur_per_day"]["value"] == 0.5
    assert k["net_saving_after_wear_eur"]["n_days"] == 3
    assert k["net_saving_after_wear_eur"]["value"] == 3.0
    rows = [_row(a, missed_eur=None) for a in range(1, 6)]
    k = build_performance_windows(rows, TODAY)["7"]["kpis"]
    assert k["regret_eur_per_day"]["status"] == "unknown"
    assert k["regret_eur_per_day"]["value"] is None


def test_recurring_cause_uses_window_parameter() -> None:
    seen: list[int] = []

    def fake(days, reference=None, window_days=7):
        seen.append(window_days)
        return {
            "days_in_window": len(days),
            "days_unknown": 0,
            "causes": [{"cause": "not_executed", "flagged": True}],
        }

    out = build_performance_windows(_rows(30), TODAY, fake)
    assert seen == [7, 14, 30]
    assert out["14"]["kpis"]["recurring_cause"]["value"] == ["not_executed"]


def test_recurring_cause_with_real_function() -> None:
    rows = [_row(a, fault_causes={"not_executed": 0.4}) for a in range(1, 5)]
    k = build_performance_windows(rows, TODAY)["7"]["kpis"]["recurring_cause"]
    assert k["status"] == "known" and k["value"] == ["not_executed"]
    assert k["n_days"] == 4


def test_recurring_cause_lists_flagged_unclassified_and_keeps_used() -> None:
    rows = [
        _row(a, fault_causes={"hold_leak": 0.1}, missed_execution_eur=0.5)
        for a in range(1, 5)
    ]
    k = build_performance_windows(rows, TODAY)["7"]["kpis"]["recurring_cause"]
    assert k["status"] == "known"
    assert k["value"] == ["hold_leak", "unclassified"]
    assert k["n_days"] == 4


def test_diagnostics_block_reads_store_and_writes_nothing() -> None:
    from homeassistant.util import dt as dt_util

    today = dt_util.now().date()
    rows = []
    for a in range(1, 5):
        r = _row(a)
        r.date = (today - timedelta(days=a)).isoformat()
        rows.append(encode_row(r))
    before = list(map(dict, rows))
    store = SimpleNamespace(rows=lambda: rows)
    coord = SimpleNamespace(finance_day_store=store)
    block = _performance_windows_block(coord)
    assert block["7"]["kpis"]["regret_eur_per_day"]["value"] == 0.5
    assert rows == before
    assert vars(coord) == {"finance_day_store": store}


def test_diagnostics_block_without_store_is_unknown() -> None:
    block = _performance_windows_block(SimpleNamespace())
    assert block["30"]["days_with_data"] == 0
    assert block["30"]["kpis"]["regret_eur_per_day"]["status"] == "unknown"


def _score(n, mae, bias, actual) -> ForecastScore:
    return ForecastScore(
        mae_kwh=mae,
        bias_pct=bias,
        pinball_p10=0.0,
        pinball_p50=0.0,
        pinball_p90=0.0,
        coverage_p10_p90=0.0,
        n=n,
        actual_kwh=actual,
    )


def _trend(
    specs: dict[int, tuple[int, float, float | None, float | None]],
    quantity: str = "load",
    fid: str = LOAD_CHAMPION_ID,
    trend: ErrorTrend | None = None,
) -> ErrorTrend:
    """``age -> (n, mae, bias_pct, actual_kwh)`` recorded as closed days."""
    trend = trend or ErrorTrend()
    for age, (n, mae, bias, actual) in specs.items():
        trend.record(
            quantity,
            fid,
            TODAY - timedelta(days=age),
            _score(n, mae, bias, actual),
        )
    return trend


def _summ(
    age: int, count: int, actual: float, predicted: float, abs_err: float
) -> tuple[date, dict]:
    """One forecast-history summary row: ``age`` days before TODAY."""
    return TODAY - timedelta(days=age), {
        "c": count,
        "as": actual,
        "ps": predicted,
        "ae": abs_err,
    }


def _hist(*rows: tuple[date, dict]) -> dict[date, dict]:
    return dict(rows)


def test_all_windows_carry_the_new_kpis_with_four_fields() -> None:
    out = build_performance_windows(
        _rows(30), TODAY, trend=_trend({1: (4, 1.0, 5.0, 8.0)})
    )
    for w in out.values():
        assert set(w["kpis"]) >= NEW
        for name in NEW:
            assert set(w["kpis"][name]) >= {"value", "n_days", "status", "reason"}


def test_load_kpis_use_the_shared_pooled_definition_per_window() -> None:
    history = _hist(
        _summ(1, 10, 20.0, 22.0, 5.0),
        _summ(2, 20, 40.0, 38.0, 5.0),
        _summ(3, 10, 10.0, 11.0, 10.0),
        _summ(9, 10, 50.0, 60.0, 20.0),
        _summ(10, 10, 30.0, 30.0, 10.0),
        _summ(20, 30, 60.0, 61.0, 15.0),
        _summ(0, 10, 5.0, 50.0, 45.0),  # today is not a closed day
    )
    out = build_performance_windows(_rows(30), TODAY, history_days=history)
    for span, ages in (
        ("7", (1, 2, 3)),
        ("14", (1, 2, 3, 9, 10)),
        ("30", (1, 2, 3, 9, 10, 20)),
    ):
        rows = [history[TODAY - timedelta(days=a)] for a in ages]
        k = out[span]["kpis"]
        bias = pooled_bias_pct(rows)
        assert k["load_bias_pct"]["value"] == round(bias, 2)
        assert k["load_bias_pct"]["n_days"] == len(ages)
        assert k["load_wape_pct"]["value"] == round(
            window_from_summaries(rows).wape_percent, 2
        )
        for name in ("load_bias_pct", "load_wape_pct"):
            assert k[name]["status"] == "known" and k[name]["reason"] is None
            assert k[name]["definition"] == LOAD_BIAS_DEFINITION_NAME
    # 7 days by hand: (22+38+11-70)/70 and 100*20/70
    k7 = out["7"]["kpis"]
    assert k7["load_bias_pct"]["value"] == round(100 / 70, 2)
    assert k7["load_wape_pct"]["value"] == round(100 * 20 / 70, 2)


def test_load_kpis_equal_the_load_forecast_metric_windows() -> None:
    history = _hist(*(_summ(a, 10, 20.0 + a, 22.0, 3.0 + a) for a in range(1, 8)))
    # #4827: the load metric scores the mature learner quarters only.
    trend = _trend(
        dict.fromkeys(range(1, 8), (4, 1.0, 5.0, 8.0)), fid=LOAD_CHAMPION_MATURE_ID
    )
    metric = build_load_forecast_metric(trend, history, TODAY)["windows"]["7"]
    assert metric["status"] == "known"
    k = build_performance_windows([], TODAY, history_days=history)["7"]["kpis"]
    assert k["load_wape_pct"]["value"] == metric["wape_pct"]
    assert k["load_bias_pct"]["value"] == metric["bias_pct"]


def test_load_kpis_ignore_the_trend_and_pv_ignores_the_history() -> None:
    trend = _trend(dict.fromkeys((1, 2, 3), (4, 1.0, 50.0, 8.0)))  # load trend
    pv = _trend(
        dict.fromkeys((1, 2, 3), (4, 1.0, 3.0, 8.0)), "pv", PV_CORRECTION_ID, trend
    )
    history = _hist(*(_summ(a, 4, 10.0, 11.0, 1.0) for a in (1, 2, 3)))
    with_hist = build_performance_windows([], TODAY, trend=pv, history_days=history)
    k = with_hist["7"]["kpis"]
    assert k["load_bias_pct"]["value"] == 10.0  # history, not the trend's 50
    assert k["pv_bias_pct"]["value"] == 3.0
    assert k["pv_wape_pct"]["value"] == round(100 * 12 / 24, 4)
    # PV KPIs are identical without history
    k2 = build_performance_windows([], TODAY, trend=pv)["7"]["kpis"]
    assert k2["pv_bias_pct"] == k["pv_bias_pct"]
    assert k2["pv_wape_pct"] == k["pv_wape_pct"]


def test_pv_uses_its_own_champion() -> None:
    trend = _trend(
        {1: (4, 1.0, 3.0, 8.0), 2: (4, 1.0, 3.0, 8.0), 3: (4, 1.0, 3.0, 8.0)},
        "pv",
        PV_CORRECTION_ID,
    )
    k = build_performance_windows([], TODAY, trend=trend)["7"]["kpis"]
    assert k["pv_bias_pct"]["value"] == 3.0
    assert k["pv_wape_pct"]["value"] == round(100 * 12 / 24, 4)
    assert k["load_bias_pct"]["status"] == "unknown"


def test_load_kpis_ignore_finance_assumptions_and_today() -> None:
    history = _hist(*(_summ(a, 4, 8.0, 9.0, 1.0) for a in (0, 1, 2, 3)))
    k = build_performance_windows([], TODAY, history_days=history)["7"]["kpis"]
    assert k["load_bias_pct"]["n_days"] == 3  # today (age 0) not counted
    assert k["load_bias_pct"]["status"] == "known"
    assert k["regret_eur_per_day"]["status"] == "unknown"


def test_load_wape_zero_actual_keeps_the_window_code() -> None:
    history = _hist(*(_summ(a, 4, 0.0, 1.0, 1.0) for a in (1, 2, 3)))
    k = build_performance_windows([], TODAY, history_days=history)["7"]["kpis"]
    for name in ("load_bias_pct", "load_wape_pct"):
        assert k[name]["value"] is None
        assert k[name]["reason"] == "zero_actual"
        assert k[name]["definition"] == LOAD_BIAS_DEFINITION_NAME


def test_load_kpis_never_emit_other_modules_reason_codes() -> None:
    cases = [
        {},
        _hist(*(_summ(a, 4, 0.0, 1.0, 1.0) for a in (1, 2, 3))),
        _hist(_summ(1, 4, 8.0, 9.0, 1.0)),
        _hist(*(_summ(a, 4, 8.0, 9.0, 1.0) for a in (1, 2, 3))),
    ]
    for history in cases:
        k = build_performance_windows([], TODAY, history_days=history)["7"]["kpis"]
        for name in ("load_bias_pct", "load_wape_pct"):
            assert k[name]["reason"] in {
                None,
                "not_recorded",
                "insufficient_days",
                "zero_actual",
            }


def test_too_few_history_days_is_unknown_not_zero() -> None:
    history = _hist(_summ(1, 4, 8.0, 9.0, 1.0), _summ(2, 4, 8.0, 9.0, 1.0))
    k = build_performance_windows([], TODAY, history_days=history)["7"]["kpis"]
    for name in ("load_bias_pct", "load_wape_pct"):
        assert k[name]["value"] is None
        assert k[name]["reason"] == "insufficient_days"
        assert k[name]["n_days"] == 2


def test_without_history_load_kpis_are_unknown_and_nothing_raises() -> None:
    for kwargs in ({}, {"history_days": {}}, {"history_days": None}):
        k = build_performance_windows(_rows(10), TODAY, **kwargs)["7"]["kpis"]
        for name in ("load_bias_pct", "load_wape_pct"):
            assert k[name]["status"] == "unknown"
            assert k[name]["reason"] == "not_recorded"
            assert k[name]["definition"] == LOAD_BIAS_DEFINITION_NAME


def test_forecast_regret_share_hand_computed_and_filters_rows() -> None:
    rows = [
        _row(9, missed_eur=4.0, missed_forecast_eur=1.0),
        _row(10, missed_eur=6.0, missed_forecast_eur=1.5),
        _row(11, missed_eur=2.0, missed_forecast_eur=0.5),
        _row(12, missed_eur=100.0, missed_forecast_eur=None),  # not counted
    ]
    out = build_performance_windows(rows, TODAY)
    share = out["14"]["kpis"]["forecast_regret_share"]
    assert share["value"] == round(3.0 / 12.0, 4)
    assert share["n_days"] == 3 and share["status"] == "known"
    assert out["7"]["kpis"]["forecast_regret_share"]["status"] == "unknown"


def test_forecast_regret_share_needs_enough_counted_days() -> None:
    rows = [
        _row(1, missed_eur=4.0, missed_forecast_eur=1.0),
        _row(2, missed_eur=4.0, missed_forecast_eur=1.0),
        _row(3, missed_eur=4.0, missed_forecast_eur=None),
    ]
    share = build_performance_windows(rows, TODAY)["7"]["kpis"]["forecast_regret_share"]
    assert share["value"] is None
    assert share["reason"] == "insufficient_days" and share["n_days"] == 2
    none = build_performance_windows(_rows(5), TODAY)["7"]["kpis"]
    assert none["forecast_regret_share"]["reason"] == "not_recorded"
    zero = [_row(a, missed_eur=0.0, missed_forecast_eur=0.0) for a in (1, 2, 3)]
    z = build_performance_windows(zero, TODAY)["7"]["kpis"]["forecast_regret_share"]
    assert z["value"] is None and z["reason"] == "zero_regret"


def test_forecast_regret_share_follows_the_equal_assumption_filter() -> None:
    rows = [_row(a, missed_eur=2.0, missed_forecast_eur=1.0) for a in (1, 2, 3)]
    rows.append(
        _row(4, efficiency_source="default", missed_eur=50.0, missed_forecast_eur=50.0)
    )
    share = build_performance_windows(rows, TODAY)["7"]["kpis"]["forecast_regret_share"]
    assert share["value"] == 0.5 and share["n_days"] == 3


def test_plan_execution_deviation_is_never_recorded() -> None:
    out = build_performance_windows(
        _rows(30), TODAY, trend=_trend({1: (4, 1.0, 2.0, 8.0)})
    )
    for w in out.values():
        k = w["kpis"]["plan_execution_deviation"]
        assert k["status"] == "unknown" and k["value"] is None
        assert k["reason"] == "not_recorded_per_day"


def test_trend_input_is_read_only() -> None:
    trend = _trend(dict.fromkeys((1, 2, 3), (4, 1.0, 2.0, 8.0)))
    before = trend.to_dict()
    build_performance_windows(_rows(5), TODAY, trend=trend)
    assert trend.to_dict() == before


def test_diagnostics_block_passes_the_coordinator_history() -> None:
    from homeassistant.util import dt as dt_util

    today = dt_util.now().date()
    days = {
        today - timedelta(days=a): SimpleNamespace(
            summary={"c": 4, "as": 8.0, "ps": 8.56, "ae": 4.0}
        )
        for a in (1, 2, 3)
    }
    coord = SimpleNamespace(history=SimpleNamespace(days=days))
    k = _performance_windows_block(coord)["7"]["kpis"]
    assert k["load_bias_pct"]["value"] == 7.0
    assert k["load_wape_pct"]["value"] == 50.0
    assert k["load_bias_pct"]["definition"] == LOAD_BIAS_DEFINITION_NAME
    # a coordinator without history (or a non-dict one) never raises
    for hist in (None, SimpleNamespace(days=[1, 2])):
        k = _performance_windows_block(SimpleNamespace(history=hist))["7"]["kpis"]
        assert k["load_bias_pct"]["reason"] == "not_recorded"


def _hold(eur: float | None, reason: str | None = None) -> dict:
    return {
        "schema": 1,
        "start_quarter": "q1",
        "end_quarter": "q2",
        "soc_start_pct": 50.0,
        "soc_end_pct": 40.0,
        "hold_kwh": 1.0,
        "realised_eur": None if eur is None else 1.0,
        "counterfactual_eur": None if eur is None else 0.5,
        "settlement_eur": eur,
        "reason": reason,
    }


def _drow(age: int, holds, today: date = TODAY) -> dict:
    return {"date": (today - timedelta(days=age)).isoformat(), "holds": holds}


def test_settled_holds_sum_per_window() -> None:
    rows = [
        _drow(1, [_hold(0.25), _hold(0.5)]),
        _drow(2, [_hold(-0.125)]),
        _drow(3, [_hold(1.0)]),
        _drow(10, [_hold(2.0)]),
        _drow(20, [_hold(4.0), _hold(8.0)]),
        _drow(40, [_hold(100.0)]),
    ]
    out = build_performance_windows([], TODAY, decision_rows=rows)
    w7, w14, w30 = (out[s]["settled_holds"] for s in ("7", "14", "30"))
    assert w7["status"] == "known" and w7["reason"] is None and w7["n_days"] == 3
    assert w7["value"] == {"count": 4, "total_eur": 1.625}
    assert w14["value"] == {"count": 5, "total_eur": 3.625}
    assert w14["n_days"] == 4
    assert w30["value"] == {"count": 7, "total_eur": 15.625}


def test_settled_holds_unknown_with_too_few_days_never_zero() -> None:
    rows = [_drow(1, [_hold(1.0)]), _drow(2, [_hold(2.0)])]
    sh = build_performance_windows([], TODAY, decision_rows=rows)["7"]["settled_holds"]
    assert sh["value"] is None and sh["status"] == "unknown"
    assert sh["reason"] == "insufficient_days" and sh["n_days"] == 2
    none = build_performance_windows([], TODAY)["7"]["settled_holds"]
    assert none["value"] is None and none["reason"] == "not_recorded"


def test_days_without_settled_data_are_not_zero_euro() -> None:
    rows = [
        _drow(1, [_hold(1.0)]),
        _drow(2, None),
        _drow(3, [_hold(None, "no_soc")]),
        _drow(4, [_hold(2.0)]),
        _drow(5, []),
        _drow(6, [_hold(3.0)]),
        {"date": "garbage", "holds": [_hold(9.0)]},
        {"holds": [_hold(9.0)]},
    ]
    sh = build_performance_windows([], TODAY, decision_rows=rows)["7"]["settled_holds"]
    assert sh["n_days"] == 3
    assert sh["value"] == {"count": 3, "total_eur": 6.0}


def _real_hold(eur: float | None, reason: str | None = None) -> dict:
    """A hold row made by the real encode function (as the capture writes it)."""
    from custom_components.alpha_ems_manager.ems.insight.hold_settlement import (
        HoldDecision,
        HoldSettlement,
        encode_settlement,
    )

    decision = HoldDecision("q1", "q2", 50.0, 40.0, 1.0)
    realised = None if eur is None else 1.0
    counter = None if eur is None else 1.0 - eur
    return encode_settlement(HoldSettlement(decision, realised, counter, eur, reason))


def test_hold_kpi_in_windows() -> None:
    rows = [
        _drow(1, [_real_hold(1.0), _real_hold(None, "no_soc")]),
        _drow(2, [_real_hold(3.0)]),
        _drow(10, [_real_hold(8.0)]),
        _drow(40, [_real_hold(100.0)]),
    ]
    out = build_performance_windows([], TODAY, decision_rows=rows)
    w7 = out["7"]["hold_settlement"]
    assert w7["status"] == "known" and w7["n_days"] == 2
    # the unsettled hold is unknown, never a 0 in the mean
    assert w7["value"] == {"mean_eur": 2.0, "holds": 2, "unknown": 1}
    assert out["14"]["hold_settlement"]["value"] == {
        "mean_eur": 4.0,
        "holds": 3,
        "unknown": 1,
    }
    assert out["30"]["hold_settlement"]["value"]["holds"] == 3


def test_hold_kpi_empty_window_and_only_unsettled_holds() -> None:
    empty = build_performance_windows([], TODAY)["7"]["hold_settlement"]
    assert empty["value"] is None and empty["reason"] == "no_reference_day"
    rows = [_drow(1, [_real_hold(None, "no_soc"), _real_hold(None, "no_wear")])]
    kpi = build_performance_windows([], TODAY, decision_rows=rows)["7"][
        "hold_settlement"
    ]
    assert kpi["value"] is None and kpi["status"] == "unknown"
    assert kpi["reason"] == "all_holds_unsettled"


def test_cycle_kpi_equals_the_day_row_sums() -> None:
    rows = [
        _row(1, cycle_count=2, cycle_net_yield_eur=1.0),
        _row(2, cycle_count=1, cycle_net_yield_eur=0.5),
        _row(3, cycle_count=0, cycle_net_yield_eur=0.0),
        _row(10, cycle_count=3, cycle_net_yield_eur=1.5),
        _row(20, cycle_count=1, cycle_net_yield_eur=-0.25),
        _row(25, cycle_count=1, cycle_net_yield_eur=0.25),
    ]
    out = build_performance_windows(rows, TODAY)
    v7 = out["7"]["cycles"]["value"]
    assert (v7["count"], v7["total_net_yield_eur"], v7["average_net_yield_eur"]) == (
        3,
        1.5,
        0.5,
    )
    v14 = out["14"]["cycles"]["value"]
    assert (v14["count"], v14["total_net_yield_eur"]) == (6, 3.0)
    assert v14["average_net_yield_eur"] == 0.5
    v30 = out["30"]["cycles"]
    assert v30["n_days"] == 6
    assert v30["value"]["count"] == 8 and v30["value"]["total_net_yield_eur"] == 3.0
    assert v30["value"]["average_net_yield_eur"] == 0.375


def test_cycle_kpi_too_few_days_is_none_with_reason() -> None:
    rows = [_row(1, cycle_count=2, cycle_net_yield_eur=1.0), _row(2, cycle_count=1)]
    kpi = build_performance_windows(rows, TODAY)["7"]["cycles"]
    assert kpi["value"] is None and kpi["reason"] == "insufficient_days"
    old = build_performance_windows(_rows(5), TODAY)["7"]["cycles"]
    assert old["value"] is None and old["reason"] == "not_recorded"


def test_cycle_kpi_unsettled_yield_is_none_not_zero() -> None:
    rows = [
        _row(1, cycle_count=2, cycle_net_yield_eur=None),
        _row(2, cycle_count=1, cycle_net_yield_eur=0.5),
        _row(3, cycle_count=0, cycle_net_yield_eur=0.0),
    ]
    v = build_performance_windows(rows, TODAY)["7"]["cycles"]["value"]
    assert v["count"] == 3
    assert v["total_net_yield_eur"] is None and v["average_net_yield_eur"] is None
    assert v["yield_reason"] == "cycles_unsettled"
    zero = [_row(a, cycle_count=0, cycle_net_yield_eur=0.0) for a in (1, 2, 3)]
    z = build_performance_windows(zero, TODAY)["7"]["cycles"]["value"]
    assert z["count"] == 0 and z["average_net_yield_eur"] is None
    assert z["yield_reason"] == "no_cycles"


def test_existing_kpis_unchanged_by_cycle_fields() -> None:
    plain = build_performance_windows(_rows(5), TODAY)
    with_cycles = build_performance_windows(
        _rows(5, cycle_count=1, cycle_net_yield_eur=0.4), TODAY
    )
    for size in ("7", "14", "30"):
        assert plain[size]["kpis"] == with_cycles[size]["kpis"]
        assert plain[size]["days_with_data"] == with_cycles[size]["days_with_data"]


def test_finance_kpis_unchanged_by_decision_rows() -> None:
    plain = build_performance_windows(_rows(5), TODAY)
    with_holds = build_performance_windows(
        _rows(5), TODAY, decision_rows=[_drow(1, [_hold(1.0)])]
    )
    for size in ("7", "14", "30"):
        assert plain[size]["kpis"] == with_holds[size]["kpis"]
        assert set(plain[size]["kpis"]) == FINANCE | NEW | {
            "net_saving_after_wear_eur_current"
        }


def test_diagnostics_block_carries_settled_holds_from_decision_store() -> None:
    from homeassistant.util import dt as dt_util

    today = dt_util.now().date()
    rows = [_drow(a, [_hold(0.5)], today) for a in range(1, 4)]
    coord = SimpleNamespace(decision_day_store=SimpleNamespace(rows=lambda: rows))
    sh = _performance_windows_block(coord)["7"]["settled_holds"]
    assert sh["value"] == {"count": 3, "total_eur": 1.5}


# --- EV session planned-versus-actual windows (#3772) ---------------------

from datetime import datetime as _dt  # noqa: E402

from custom_components.alpha_ems_manager.ems.ev.sessions import (  # noqa: E402
    ChargeSession,
)
from custom_components.alpha_ems_manager.ems.insight.performance_windows import (  # noqa: E402
    ev_session_kpis,
)


def _ev(day: date, plan: bool = True, kwh: float = 60.0) -> ChargeSession:
    start = _dt(day.year, day.month, day.day, 23, 0)
    p = (
        {
            "kwh": 62.0,
            "max_kw": 11.0,
            "cost_eur": 12.0,
            "kwh_per_pct": 1.0,
            "start": start.isoformat(),
        }
        if plan
        else None
    )
    return ChargeSession(
        start,
        start.weekday(),
        23,
        kwh,
        10.0,
        "winter",
        plug_in=None,
        run_end=start,
        charging_min=360.0,
        soc_plug_in=20.0,
        soc_unplug=80.0,
        power_max_kw=10.0,
        plan=p,
    )


def test_ev_sessions_placed_by_start_date_in_closed_days_only() -> None:
    sessions = [
        _ev(TODAY),  # today: excluded
        _ev(TODAY - timedelta(days=1)),
        _ev(TODAY - timedelta(days=7)),  # first closed day of the 7 window
        _ev(TODAY - timedelta(days=8)),  # size + 1: excluded from 7
    ]
    w7 = ev_session_kpis(sessions, TODAY, 7, {})
    w14 = ev_session_kpis(sessions, TODAY, 14, {})
    assert w7["sessions"] == 2
    assert w14["sessions"] == 3


def test_ev_session_start_is_dated_in_the_given_local_zone() -> None:
    from dataclasses import replace
    from datetime import UTC
    from zoneinfo import ZoneInfo

    # 23:30 UTC on the day before TODAY is 00:30 on TODAY in Amsterdam (summer
    # and winter alike are one or two hours ahead): a local-day session of TODAY,
    # which is not a closed day, while its UTC date would put it inside.
    yesterday = TODAY - timedelta(days=1)
    s = _ev(yesterday)
    start = _dt(yesterday.year, yesterday.month, yesterday.day, 23, 30, tzinfo=UTC)
    s = replace(s, start=start)
    tz = ZoneInfo("Europe/Amsterdam")
    assert ev_session_kpis([s], TODAY, 7, {}, tz)["sessions"] == 0
    assert ev_session_kpis([s], TODAY, 7, {}, UTC)["sessions"] == 1


def test_ev_sessions_unknown_reasons() -> None:
    none = ev_session_kpis([], TODAY, 7, {})
    assert {k["reason"] for k in none["kpis"].values()} == {"no_sessions_in_window"}
    noplan = ev_session_kpis(
        [_ev(TODAY - timedelta(days=d), plan=False) for d in (1, 2, 3)], TODAY, 7, {}
    )
    assert noplan["with_plan"] == 0
    assert {k["reason"] for k in noplan["kpis"].values()} == {"no_plan_in_window"}
    few = ev_session_kpis(
        [_ev(TODAY - timedelta(days=d)) for d in (1, 2)], TODAY, 7, {}
    )
    k = few["kpis"]["kwh_delta_mean"]
    assert (k["status"], k["value"], k["reason"], k["n_days"]) == (
        "unknown",
        None,
        "insufficient_sessions",
        2,
    )


def test_ev_sessions_known_with_three_compared() -> None:
    sessions = [
        _ev(TODAY - timedelta(days=d), kwh=k) for d, k in ((1, 60), (2, 61), (3, 62))
    ]
    kpis = ev_session_kpis(sessions, TODAY, 7, {})["kpis"]
    assert kpis["kwh_delta_mean"]["value"] == pytest.approx(-1.0)
    assert kpis["kwh_per_pct_delta_mean"]["value"] == pytest.approx(0.0167, abs=1e-3)
    assert kpis["kwh_per_pct_delta_mean"]["status"] == "known"
    assert kpis["cost_eur_delta_mean"]["status"] == "unknown"


def test_build_windows_carries_ev_sessions_next_to_kpis() -> None:
    out = build_performance_windows([], TODAY)
    for w in out.values():
        assert len(w["kpis"]) == 11
        assert w["ev_sessions"]["sessions"] == 0
    sessions = [_ev(TODAY - timedelta(days=d)) for d in (1, 2, 3)]
    out = build_performance_windows([], TODAY, ev_sessions=sessions, prices={})
    assert out["7"]["ev_sessions"]["kpis"]["kwh_delta_mean"]["status"] == "known"


CAUSE_KEYS = {
    "missing_wear_rate_eur_per_dc_kwh",
    "missing_stored_value_rate_eur_kwh",
    "missing_efficiency_source",
    "missing_wear_cpy_known",
    "tuple_mismatch_days",
    "backfilled_days",
    "days_short_of_min",
}


def test_all_rows_lack_stored_value_rate_are_kept_and_counted() -> None:
    w = build_performance_windows(_rows(5, stored_value_rate_eur_kwh=None), TODAY)["7"]
    assert set(w["exclusion_causes"]) == CAUSE_KEYS
    assert all(type(v) is int for v in w["exclusion_causes"].values())
    assert w["exclusion_causes"]["missing_stored_value_rate_eur_kwh"] == 5
    assert w["exclusion_causes"]["missing_wear_rate_eur_per_dc_kwh"] == 0
    assert w["exclusion_causes"]["missing_efficiency_source"] == 0
    assert w["reason_detail"] is None
    assert w["days_with_data"] == 5 and w["excluded_days"] == 0


@pytest.mark.parametrize(
    "field",
    [
        "efficiency_source",
        "wear_cpy_known",
    ],
)
def test_each_missing_field_alone_is_named(field: str) -> None:
    w = build_performance_windows(_rows(4, **{field: None}), TODAY)["7"]
    assert w["exclusion_causes"][f"missing_{field}"] == 4
    assert w["reason_detail"] == f"missing_assumption:{field}"


def test_all_present_has_no_cause() -> None:
    w = build_performance_windows(_rows(5), TODAY)["7"]
    assert w["exclusion_causes"] == dict.fromkeys(CAUSE_KEYS, 0)
    assert w["reason_detail"] is None


def test_mixed_tuples_count_mismatch_days() -> None:
    rows = _rows(2) + [_row(a, efficiency_source="default") for a in (3, 4, 5)]
    w = build_performance_windows(rows, TODAY)["7"]
    assert w["days_with_data"] == 2
    assert w["exclusion_causes"]["tuple_mismatch_days"] == 3
    assert w["exclusion_causes"]["days_short_of_min"] == 1
    assert w["reason_detail"] == "assumption_tuple_mismatch:efficiency_source"
    assert w["kpis"]["regret_eur_per_day"]["reason"] == "insufficient_days"


@pytest.mark.parametrize(("kept", "short"), [(0, 3), (2, 1), (3, 0), (5, 0)])
def test_days_short_of_min(kept: int, short: int) -> None:
    w = build_performance_windows(_rows(kept), TODAY)["7"]
    assert w["days_with_data"] == kept
    assert w["exclusion_causes"]["days_short_of_min"] == short


def test_building_windows_does_not_modify_the_input_rows() -> None:
    import copy

    rows = [*_rows(3), _row(4, stored_value_rate_eur_kwh=None)]
    before = copy.deepcopy(rows)
    build_performance_windows(rows, TODAY)
    assert rows == before


def test_backfilled_days_with_the_same_source_fill_the_window() -> None:
    """AC-4/AC-5: three backfilled days are no longer empty or missing a source."""
    rows = _rows(3, efficiency_source="backfill:learned")
    w = build_performance_windows(rows, TODAY)["7"]
    assert w["days_with_data"] == 3
    assert w["backfilled_days"] == 3
    assert w["exclusion_causes"]["backfilled_days"] == 3
    assert w["reason_detail"] is None
    assert w["kpis"]["regret_eur_per_day"]["status"] == "known"


def test_native_and_backfilled_days_of_one_source_mix() -> None:
    rows = [
        _row(1, efficiency_source="learned"),
        _row(2, efficiency_source="backfill:learned"),
        _row(3, efficiency_source="backfill:learned"),
    ]
    w = build_performance_windows(rows, TODAY)["7"]
    assert w["days_with_data"] == 3
    assert w["backfilled_days"] == 2
    assert w["exclusion_causes"]["tuple_mismatch_days"] == 0


def test_backfilled_day_of_another_source_is_excluded() -> None:
    rows = [
        _row(1, efficiency_source="learned"),
        _row(2, efficiency_source="learned"),
        _row(3, efficiency_source="learned"),
        _row(4, efficiency_source="backfill:last_trusted"),
        _row(5, efficiency_source="unresolved"),
    ]
    w = build_performance_windows(rows, TODAY)["7"]
    assert w["days_with_data"] == 3
    assert w["excluded_days"] == 2
    assert w["backfilled_days"] == 0
    assert w["exclusion_causes"]["tuple_mismatch_days"] == 2


def test_unresolved_days_form_their_own_tuple() -> None:
    w = build_performance_windows(_rows(4, efficiency_source="unresolved"), TODAY)["7"]
    assert w["days_with_data"] == 4
    assert w["reason_detail"] is None


# --- net_saving_after_wear_eur_current (issue #5120) ---------------------------

CURRENT = "net_saving_after_wear_eur_current"


def test_restated_kpi_covers_two_wear_bases_and_names_tuple_and_rate() -> None:
    # Newest 4 days: cpy known, rate 0.04. Older 3 days: cpy unknown, rate 0.02.
    rows = [
        _row(a, wear_rate_eur_per_dc_kwh=0.04, net_result_eur=1.0) for a in (1, 2, 3, 4)
    ]
    rows += [
        _row(
            a,
            wear_cpy_known=False,
            wear_rate_eur_per_dc_kwh=0.02,
            net_result_eur=1.0,
            wear_eur=0.2,
        )
        for a in (5, 6, 7)
    ]
    out = build_performance_windows(rows, TODAY)["7"]
    # AC-1: original KPI keeps only the reference-tuple days.
    assert out["days_with_data"] == 4
    assert out["kpis"]["net_saving_after_wear_eur"]["value"] == 4.0
    k = out["kpis"][CURRENT]
    # restated: 1.0 + 0.2 - 0.2 * 0.04 / 0.02 = 0.8 each
    assert k["value"] == pytest.approx(4.0 + 3 * 0.8)
    assert k["n_days"] == 7 and k["status"] == "known"
    assert k["restated_days"] == 3 and k["excluded"] == []
    assert k["tuple"] == {"efficiency_source": "measured", "wear_cpy_known": True}
    assert k["wear_rate_eur_per_dc_kwh"] == 0.04
    assert k["estimate"] is True


def test_restated_kpi_excludes_other_source_and_missing_rate_with_reason() -> None:
    rows = [_row(a) for a in (1, 2, 3)]
    rows.append(_row(4, efficiency_source="default"))
    rows.append(_row(5, efficiency_source="default"))
    rows.append(_row(6, wear_cpy_known=False, wear_rate_eur_per_dc_kwh=None))
    rows.append(_row(7, wear_cpy_known=False, wear_rate_eur_per_dc_kwh=0.0))
    k = build_performance_windows(rows, TODAY)["7"]["kpis"][CURRENT]
    assert k["value"] == 3.0 and k["n_days"] == 3 and k["restated_days"] == 0
    assert k["excluded"] == [
        ["efficiency_source_not_restatable", 2],
        ["missing_wear_rate_eur_per_dc_kwh", 2],
    ]


def test_restated_kpi_names_missing_inputs_and_needs_min_days() -> None:
    rows = [_row(1), _row(2), _row(3, efficiency_source=None)]
    rows.append(_row(4, net_result_eur=None))
    rows.append(_row(5, wear_eur=None))
    rows.append(_row(6, wear_cpy_known=None))
    k = build_performance_windows(rows, TODAY)["7"]["kpis"][CURRENT]
    assert k["status"] == "unknown" and k["reason"] == "insufficient_days_with_value"
    assert k["n_days"] == 2
    assert k["excluded"] == [
        ["missing_efficiency_source", 1],
        ["missing_net_result_eur", 1],
        ["missing_wear_cpy_known", 1],
        ["missing_wear_eur", 1],
    ]


def test_restated_kpi_without_reference_or_rate_is_unknown() -> None:
    assert build_performance_windows([], TODAY)["7"]["kpis"][CURRENT]["reason"] == (
        "no_reference_day"
    )
    rows = _rows(4, wear_rate_eur_per_dc_kwh=None)
    k = build_performance_windows(rows, TODAY)["7"]["kpis"][CURRENT]
    assert k["reason"] == "no_reference_wear_rate" and k["value"] is None


def test_restated_kpi_works_when_original_kpi_is_short_of_min_days() -> None:
    # Only 1 day on the reference tuple: original KPIs unknown, restated known.
    rows = [_row(1, wear_rate_eur_per_dc_kwh=0.04)]
    rows += [_row(a, wear_cpy_known=False) for a in (2, 3)]
    out = build_performance_windows(rows, TODAY)["7"]
    assert out["kpis"]["net_saving_after_wear_eur"]["status"] == "unknown"
    assert out["kpis"][CURRENT]["status"] == "known"
    assert out["kpis"][CURRENT]["n_days"] == 3


def test_restated_kpi_is_identical_for_rows_from_before_the_change() -> None:
    # Old stored rows lack the newer keys; decode, then restate as usual.
    rows = [_row(a, wear_rate_eur_per_dc_kwh=0.04) for a in (1, 2)]
    rows += [_row(3, wear_cpy_known=False, wear_rate_eur_per_dc_kwh=0.02)]
    direct = build_performance_windows(rows, TODAY)["7"]["kpis"][CURRENT]
    stored = []
    for r in rows:
        data = dict(encode_row(r))
        for key in ("missed_execution_eur", "stored_value_rate_eur_kwh"):
            data.pop(key, None)
        stored.append(data)
    decoded = [decode_finance_row(d) for d in stored]
    old = build_performance_windows([d for d in decoded if d is not None], TODAY)["7"][
        "kpis"
    ][CURRENT]
    assert old["value"] == direct["value"] == pytest.approx(2.0 + 0.8)
    assert old["restated_days"] == 1


def test_diagnostics_block_publishes_restated_kpi() -> None:
    from homeassistant.util import dt as dt_util

    today = dt_util.now().date()
    rows = []
    for a in range(1, 5):
        r = _row(a, wear_cpy_known=a % 2 == 0)
        r.date = (today - timedelta(days=a)).isoformat()
        rows.append(encode_row(r))
    block = _performance_windows_block(
        SimpleNamespace(finance_day_store=SimpleNamespace(rows=lambda: rows))
    )
    k = block["7"]["kpis"][CURRENT]
    assert k["status"] == "known" and k["n_days"] == 4
    assert block["7"]["kpis"]["net_saving_after_wear_eur"]["status"] == "unknown"


def test_diagnostics_block_applies_the_correction_overlay() -> None:
    from homeassistant.util import dt as dt_util

    from custom_components.alpha_ems_manager.ems.insight import (
        correction_overlay as co,
    )

    today = dt_util.now().date()
    rows = []
    for a in range(1, 5):
        r = _row(a)
        r.date = (today - timedelta(days=a)).isoformat()
        rows.append(encode_row(r))
    day = (today - timedelta(days=1)).isoformat()
    overlay, _ = co.parse_entries(
        [
            {
                "day": day,
                "field": "missed_eur",
                "corrected": 2.5,
                "original": 0.5,
                "basis": "calculated",
                "reason": "synthetic",
            }
        ]
    )
    store = SimpleNamespace(rows=lambda: rows)
    raw = _performance_windows_block(SimpleNamespace(finance_day_store=store))
    block = _performance_windows_block(
        SimpleNamespace(finance_day_store=store, correction_overlay=overlay)
    )
    assert raw["7"]["kpis"]["regret_eur_per_day"]["value"] == 0.5
    assert block["7"]["kpis"]["regret_eur_per_day"]["value"] == 1.0  # (2.5+3*0.5)/4
