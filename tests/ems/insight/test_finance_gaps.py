from custom_components.alpha_ems_manager.ems.insight.finance_gaps import (
    unfigured_days_attributes,
    unfigured_finance_days,
)


def test_none_and_absent_figures_are_listed_ascending_unique() -> None:
    rows = [
        {"date": "2026-12-21", "actual_net_cost_eur": None},
        {"date": "2026-12-20"},
        {"date": "2026-12-20", "actual_net_cost_eur": None},
        {"date": "2026-12-19", "actual_net_cost_eur": 0.0},
        {"date": "2026-12-18", "actual_net_cost_eur": 1.5},
    ]
    assert unfigured_finance_days(rows) == ["2026-12-20", "2026-12-21"]


def test_invalid_dates_and_non_rows_are_ignored() -> None:
    rows = [{"date": "bad"}, {}, None, "x", {"date": None}]
    assert unfigured_finance_days(rows) == []


def test_non_numeric_and_bool_figures_count() -> None:
    rows = [
        {"date": "2026-12-01", "actual_net_cost_eur": "1.0"},
        {"date": "2026-12-02", "actual_net_cost_eur": True},
        {"date": "2026-12-03", "actual_net_cost_eur": 3},
    ]
    assert unfigured_finance_days(rows) == ["2026-12-01", "2026-12-02"]


def test_attributes_cap_at_eight_most_recent_with_full_total() -> None:
    rows = [{"date": f"2026-12-{d:02d}"} for d in range(1, 11)]
    attrs = unfigured_days_attributes(rows)
    assert attrs["unfigured_days_total"] == 10
    assert attrs["unfigured_days"] == [f"2026-12-{d:02d}" for d in range(3, 11)]
    assert unfigured_days_attributes([]) == {
        "unfigured_days": [],
        "unfigured_days_total": 0,
    }
