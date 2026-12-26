"""Tests for the per-date savings reconciliation (pure)."""

from __future__ import annotations

import json
from types import SimpleNamespace

from custom_components.alpha_ems_manager.ems.insight.day_history import FinanceDay
from custom_components.alpha_ems_manager.ems.insight.return_levels import (
    savings_reconciliation,
)


def _led(d: str, total, plain) -> SimpleNamespace:
    return SimpleNamespace(date=d, total_eur=total, self_consumption_total_eur=plain)


def _fin(d: str, base, real) -> FinanceDay:
    return FinanceDay(
        date=d, plain_self_consumption_cost_eur=base, actual_net_cost_eur=real
    )


def test_rows_difference_and_only_in_lists() -> None:
    out = savings_reconciliation(
        [
            _led("2026-12-01", 5.0, 1.0),
            _led("2026-12-02", 2.0, 1.5),
            _led("2026-11-30", 1, 0),
        ],
        [
            _fin("2026-12-01", 4.0, 3.5),
            _fin("2026-12-02", 3.0, 2.0),
            _fin("2026-12-03", 1, 1),
        ],
        {"value": 6.08, "days": 2, "window": "a/b"},
        {"value": 0.48, "days": 7, "window": "c/d"},
    )
    assert [r["date"] for r in out["rows"]] == ["2026-12-01", "2026-12-02"]
    first = out["rows"][0]
    assert (first["ledger_saving_eur"], first["evaluation_saving_eur"]) == (4.0, 0.5)
    assert first["difference_eur"] == 3.5
    assert out["only_in_ledger"] == ["2026-11-30"]
    assert out["only_in_evaluation"] == ["2026-12-03"]
    assert out["common_days"] == 2
    assert out["common_total_ledger_eur"] == 4.5
    assert out["common_total_evaluation_eur"] == 1.5
    assert out["common_total_difference_eur"] == 3.0
    assert out["ledger_headline"] == {"value_eur": 6.08, "days": 2, "window": "a/b"}
    assert out["evaluation_headline"]["value_eur"] == 0.48
    assert out["reason"] is None
    json.dumps(out)


def test_missing_figures_are_none_with_reason_not_zero() -> None:
    out = savings_reconciliation(
        [_led("2026-12-01", 5.0, None)], [_fin("2026-12-01", 4.0, None)]
    )
    row = out["rows"][0]
    assert row["ledger_saving_eur"] is None
    assert row["evaluation_saving_eur"] is None
    assert row["difference_eur"] is None
    assert "self_consumption_total_eur missing" in row["reason"]
    assert "actual_net_cost_eur missing" in row["reason"]
    assert out["common_days"] == 0
    assert out["common_total_difference_eur"] is None


def test_empty_sources() -> None:
    out = savings_reconciliation(None, [])
    assert out["rows"] == [] and out["reason"] == "no date present in both sources"
    assert out["ledger_headline"]["value_eur"] is None
