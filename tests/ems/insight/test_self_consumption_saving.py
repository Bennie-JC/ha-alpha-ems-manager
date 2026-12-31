"""One definition of savings versus self-consumption over sealed ledger days."""

from __future__ import annotations

from types import SimpleNamespace

from custom_components.alpha_ems_manager.ems.insight.day_history import FinanceDay
from custom_components.alpha_ems_manager.ems.insight.return_levels import (
    return_levels,
)
from custom_components.alpha_ems_manager.ems.insight.self_consumption_saving import (
    savings_vs_self_consumption,
)


def _ledger(n: int = 10) -> list[SimpleNamespace]:
    return [
        SimpleNamespace(
            date=f"2026-12-{i:02d}",
            total_eur=2.0,
            realized_eur=9.0,
            self_consumption_total_eur=1.5 if i <= 7 else None,
        )
        for i in range(1, n + 1)
    ]


def _rows(n: int = 10) -> list[FinanceDay]:
    # Definition B saving is 1.00 per day (baseline 5 minus actual 4).
    return [
        FinanceDay(
            date=f"2026-12-{i:02d}",
            actual_net_cost_eur=4.0,
            plain_self_consumption_cost_eur=5.0,
            cash_saving_eur=1.0,
        )
        for i in range(1, n + 1)
    ]


def test_ac1_function_sums_days_with_baseline() -> None:
    out = savings_vs_self_consumption(_ledger())
    assert out["eur"] == 3.5
    assert out["days_used"] == 7
    assert (out["date_from"], out["date_to"]) == ("2026-12-01", "2026-12-07")
    assert out["excluded"] == [
        {"date": f"2026-12-{i:02d}", "reason": "self_consumption_total_eur missing"}
        for i in (8, 9, 10)
    ]


def test_realized_eur_used_when_total_missing() -> None:
    day = SimpleNamespace(
        date="2026-12-01",
        total_eur=None,
        realized_eur=3.0,
        self_consumption_total_eur=1.0,
    )
    assert savings_vs_self_consumption([day])["eur"] == 2.0


def test_ac3_no_qualifying_day_is_none_with_reason() -> None:
    for days in ([], [d for d in _ledger() if d.date > "2026-12-07"], None):
        out = savings_vs_self_consumption(days)
        assert out["eur"] is None
        assert out["days_used"] == 0
        assert out["reason"]


def test_ac2_return_levels_uses_ledger_not_day_rows() -> None:
    out = return_levels(_rows(), ledger_days=_ledger())
    month = out["month"]
    assert month["saving_vs_plain_self_consumption_eur"] == 3.5
    assert month["saving_days_used"] == [f"2026-12-{i:02d}" for i in range(1, 8)]
    assert month["evaluation_saving_eur"] == 10.0
    assert [e["date"] for e in month["saving_days_excluded"]] == [
        "2026-12-08",
        "2026-12-09",
        "2026-12-10",
    ]
    # Unchanged: the no-battery saving still sums the stored cash saving.
    assert month["saving_vs_no_battery_eur"] == 10.0
    assert out["day"]["saving_vs_plain_self_consumption_eur"] is None
    week = out["last_7_days"]
    assert week["saving_vs_plain_self_consumption_eur"] == 2.0  # 04..07


def test_missing_ledger_day_is_listed_and_dropped() -> None:
    out = return_levels(_rows(3), ledger_days=_ledger()[:2])["month"]
    assert out["saving_vs_plain_self_consumption_eur"] == 1.0
    assert out["saving_days_excluded"] == [
        {"date": "2026-12-03", "reasons": ["no sealed ledger day"]}
    ]


def test_without_ledger_days_day_row_definition_is_unchanged() -> None:
    out = return_levels(_rows())["month"]
    assert out["saving_vs_plain_self_consumption_eur"] == 10.0
    assert "evaluation_saving_eur" not in out
