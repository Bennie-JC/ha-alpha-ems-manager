"""Tests for the performance windows (pure builder and diagnostics wiring)."""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

from custom_components.alpha_ems_manager.diagnostics import (
    _performance_windows_block,
)
from custom_components.alpha_ems_manager.ems.insight.day_history import (
    FinanceDay,
    encode_row,
)
from custom_components.alpha_ems_manager.ems.insight.performance_windows import (
    build_performance_windows,
)

TODAY = date(2026, 6, 20)


def _row(age: int, **kw) -> FinanceDay:
    base = {
        "wear_rate_eur_per_dc_kwh": 0.031,
        "stored_value_rate_eur_kwh": 0.117,
        "efficiency_source": "measured",
        "missed_eur": 0.5,
        "missed_execution_eur": 0.1,
        "net_result_eur": 1.0,
        "wear_eur": 0.2,
    }
    base.update(kw)
    return FinanceDay(date=(TODAY - timedelta(days=age)).isoformat(), **base)


def _rows(n: int, **kw) -> list[FinanceDay]:
    return [_row(a, **kw) for a in range(1, n + 1)]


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
        for k in out[size]["kpis"].values():
            assert k["status"] == "unknown"
            assert k["value"] is None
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
    rows[1] = _row(2, wear_rate_eur_per_dc_kwh=0.05, missed_eur=100.0)
    rows[2] = _row(3, stored_value_rate_eur_kwh=0.2, missed_eur=100.0)
    rows[3] = _row(4, efficiency_source="default", missed_eur=100.0)
    rows[4] = _row(5, efficiency_source=None, missed_eur=100.0)
    out = build_performance_windows(rows, TODAY)["7"]
    assert out["days_with_data"] == 3
    assert out["excluded_days"] == 4
    assert out["kpis"]["regret_eur_per_day"]["value"] == 0.5


def test_reference_is_newest_day_with_all_three() -> None:
    rows = [_row(1, efficiency_source=None), *_rows(8)[1:]]
    rows[1] = _row(2, wear_rate_eur_per_dc_kwh=0.04)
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
