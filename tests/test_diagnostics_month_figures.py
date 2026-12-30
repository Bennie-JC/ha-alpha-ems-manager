"""The finance_days.month_figures block (#4720). Invented data only."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import diagnostics as diag
from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.insight.day_history import (
    FinanceDay,
    aggregate,
    decode_row,
    encode_row,
)

NOW = datetime(2030, 1, 20, 12, 0, tzinfo=UTC)


def _fix_clock(monkeypatch):
    monkeypatch.setattr(diag.dt_util, "now", lambda *a, **k: NOW)


def _rows():
    # Day 3 is a gap day (no row); day 2 has no net_result and no actual.
    return [
        encode_row(
            FinanceDay(
                date="2030-01-01",
                actual_net_cost_eur=1.0,
                cost_without_battery_eur=3.0,
                net_result_eur=2.0,
            )
        ),
        encode_row(FinanceDay(date="2030-01-02", cost_without_battery_eur=4.0)),
        encode_row(
            FinanceDay(
                date="2030-01-04",
                actual_net_cost_eur=2.0,
                cost_without_battery_eur=5.0,
                net_result_eur=3.5,
            )
        ),
    ]


def _aggs(rows):
    decoded = [decode_row(r) for r in rows]
    return {"month": aggregate([d for d in decoded if d], "month")}


def _flow(day):
    return SimpleNamespace(start=datetime(2030, 1, day, 6, tzinfo=UTC))


def _coord(net_month=4.0, days=(1, 2, 4)):
    return SimpleNamespace(
        insight=SimpleNamespace(net_month_eur=net_month),
        ems_shadow=SimpleNamespace(
            net_return=SimpleNamespace(_flows=[_flow(d) for d in days])
        ),
    )


def test_both_figures_counts_and_difference(monkeypatch):
    _fix_clock(monkeypatch)
    block = diag._month_figures_block(_coord(), _aggs(_rows()))
    assert block["month"] == "2030-01"
    assert block["insight_net_month_eur"] == 4.0
    assert block["insight_days_covered"] == 3
    assert block["aggregate_net_result_eur"] == 5.5
    assert block["aggregate_days_with_value"] == 2
    assert block["aggregate_days_total"] == 3
    assert block["difference_eur"] == 1.5
    assert set(block["definitions"]) == {
        "insight_net_month_eur",
        "aggregate_net_result_eur",
    }


def test_per_post_day_counts_differ(monkeypatch):
    _fix_clock(monkeypatch)
    block = diag._month_figures_block(_coord(), _aggs(_rows()))
    assert block["field_days"] == {
        "actual": 2,
        "without_battery": 3,
        "net_result": 2,
    }


def test_missing_sides_are_none_with_reason(monkeypatch):
    _fix_clock(monkeypatch)
    no_insight = diag._month_figures_block(_coord(net_month=None), _aggs(_rows()))
    assert no_insight["insight_net_month_eur"] is None
    assert no_insight["insight_reason"]
    assert no_insight["difference_eur"] is None
    assert no_insight["difference_reason"]
    no_agg = diag._month_figures_block(_coord(), {"month": {}})
    assert no_agg["aggregate_net_result_eur"] is None
    assert no_agg["aggregate_days_with_value"] is None
    assert no_agg["aggregate_reason"]
    assert no_agg["difference_eur"] is None
    only_actual = [encode_row(FinanceDay(date="2030-01-01", actual_net_cost_eur=1.0))]
    nothing = diag._month_figures_block(_coord(), _aggs(only_actual))
    assert nothing["aggregate_net_result_eur"] is None
    assert nothing["aggregate_days_with_value"] == 0
    assert nothing["difference_eur"] is None


def test_unreadable_coordinator_does_not_raise(monkeypatch):
    _fix_clock(monkeypatch)
    block = diag._month_figures_block(SimpleNamespace(), None)
    assert block["insight_net_month_eur"] is None
    assert block["insight_days_covered"] is None
    assert block["aggregate_net_result_eur"] is None


async def test_report_carries_block_and_changes_nothing_else(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    rows = _rows()
    coordinator.finance_day_store = SimpleNamespace(
        rows=lambda: list(rows), period_records=lambda: {}
    )
    expected = diag._finance_days_block(coordinator)
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    finance = payload["finance_days"]
    assert "month_figures" in finance
    assert finance["month_figures"]["definitions"]
    rest = {
        k: v
        for k, v in finance.items()
        if k
        not in (
            "import_energy_check",
            "quarter_history_vs_day_row",
            "month_figures",
            "cash_saving_reproduction",
        )
    }
    assert json.dumps(rest, default=str, sort_keys=True) == json.dumps(
        expected, default=str, sort_keys=True
    )


def test_reason_day_count_mismatch(monkeypatch):
    _fix_clock(monkeypatch)
    block = diag._month_figures_block(_coord(), _aggs(_rows()))
    reason = block["difference_reason"]
    assert "day-count mismatch" in reason
    assert "3" in reason and "2" in reason


def test_reason_equal_day_sets_mentions_revaluation(monkeypatch):
    _fix_clock(monkeypatch)
    block = diag._month_figures_block(_coord(days=(1, 4)), _aggs(_rows()))
    assert block["insight_days_covered"] == block["aggregate_days_with_value"] == 2
    assert block["difference_eur"] == 1.5
    assert "stored-value revaluation" in block["difference_reason"]


def test_reason_none_on_zero_difference(monkeypatch):
    _fix_clock(monkeypatch)
    block = diag._month_figures_block(
        _coord(net_month=5.5, days=(1, 4)), _aggs(_rows())
    )
    assert block["difference_eur"] == 0
    assert block["difference_reason"] is None


def test_missing_reason_unchanged(monkeypatch):
    _fix_clock(monkeypatch)
    block = diag._month_figures_block(_coord(net_month=None), _aggs(_rows()))
    assert block["difference_reason"] == "one of the two figures is missing"
    assert block["difference_eur"] is None


def _ledger_day(day, total):
    return SimpleNamespace(date=f"2030-01-{day:02d}", total_eur=total)


def _coord_with_ledger(days, rows):
    coord = _coord()
    coord.ems_shadow.net_return.sealed_days = lambda: days
    coord.finance_day_store = SimpleNamespace(rows=lambda: rows)
    return coord


def test_ledger_days_without_row_listed_with_amount(monkeypatch):  # AC-2, AC-3
    _fix_clock(monkeypatch)
    rows = _rows()
    ledger = [_ledger_day(1, 2.0), _ledger_day(3, 0.72), _ledger_day(4, 3.5)]
    block = diag._month_figures_block(_coord_with_ledger(ledger, rows), _aggs(rows))
    assert block["ledger_days_without_row"] == [
        {"date": "2030-01-03", "net_result_eur": 0.72}
    ]
    assert "2030-01-03 (0.72 EUR)" in block["difference_reason"]


def test_ledger_days_without_row_empty_when_covered(monkeypatch):
    _fix_clock(monkeypatch)
    rows = _rows()
    ledger = [_ledger_day(1, 2.0), _ledger_day(4, 3.5), _ledger_day(31, 1.0)]
    block = diag._month_figures_block(_coord_with_ledger(ledger[:2], rows), _aggs(rows))
    assert block["ledger_days_without_row"] == []
    assert "ledger days without" not in block["difference_reason"]


def test_ledger_days_without_row_unreadable_ledger_is_empty(monkeypatch):
    _fix_clock(monkeypatch)
    block = diag._month_figures_block(_coord(), _aggs(_rows()))
    assert block["ledger_days_without_row"] == []
