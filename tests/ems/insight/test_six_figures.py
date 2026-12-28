"""Six separated figures per day, month and year from stored rows."""

from __future__ import annotations

from datetime import date

import pytest

from custom_components.alpha_ems_manager.ems.insight.day_history import FinanceDay
from custom_components.alpha_ems_manager.ems.insight.six_figures import six_figures

NAMES = (
    "bill_saving_eur",
    "wear_cost_eur",
    "net_return_eur",
    "solar_benefit_eur",
    "battery_benefit_eur",
    "ems_extra_eur",
)


def _regime(d: date) -> str:
    return "new" if d >= date(2026, 3, 15) else "old"


def _day(iso: str, **kw) -> FinanceDay:
    base = dict(  # noqa: C408
        cash_saving_eur=2.0,
        wear_eur=0.5,
        stored_value_eur=0.25,
        net_result_eur=1.75,
        cost_no_solar_no_battery_eur=5.0,
        cost_without_battery_eur=3.0,
        plain_self_consumption_cost_eur=-1.0,
        actual_net_cost_eur=-2.75,
    )
    base.update(kw)
    return FinanceDay(date=iso, **base)


def test_scopes_units_and_basis() -> None:
    out = six_figures([_day("2026-03-01")], _regime)
    for scope in ("day", "month", "year"):
        block = out[scope]["by_regime"]["old"]
        for n in NAMES:
            assert block[n]["unit"] == "EUR"
            assert block[n]["basis"]


def test_formulas_and_stored_value_separate() -> None:
    b = six_figures([_day("2026-03-01")], _regime)["day"]["by_regime"]["old"]
    assert b["bill_saving_eur"]["value"] == pytest.approx(2.0)
    assert b["wear_cost_eur"]["value"] == pytest.approx(0.5)
    assert b["net_return_eur"]["value"] == pytest.approx(1.5)
    assert b["stored_value_eur"]["value"] == pytest.approx(0.25)
    assert b["solar_benefit_eur"]["value"] == pytest.approx(2.0)
    assert b["battery_benefit_eur"]["value"] == pytest.approx(1.75)
    assert b["ems_extra_eur"]["value"] == pytest.approx(1.75)


def test_month_and_year_sum_over_days() -> None:
    days = [_day("2026-03-01"), _day("2026-03-02"), _day("2026-02-01")]
    out = six_figures(days, _regime)
    assert out["day"]["by_regime"]["old"]["days"] == 1
    assert out["month"]["by_regime"]["old"]["net_return_eur"]["value"] == 3.0
    assert out["year"]["by_regime"]["old"]["net_return_eur"]["value"] == 4.5


def test_missing_input_affects_only_that_figure() -> None:
    b = six_figures([_day("2026-03-01", cost_no_solar_no_battery_eur=None)], _regime)[
        "day"
    ]["by_regime"]["old"]
    assert b["solar_benefit_eur"]["value"] is None
    assert "cost_no_solar_no_battery_eur" in b["solar_benefit_eur"]["reason"]
    assert b["net_return_eur"]["value"] == pytest.approx(1.5)
    assert b["ems_extra_eur"]["value"] == pytest.approx(1.75)


def test_incomplete_day_is_skipped_not_zeroed() -> None:
    days = [_day("2026-03-01"), _day("2026-03-02", wear_eur=None)]
    m = six_figures(days, _regime)["month"]["by_regime"]["old"]
    assert m["net_return_eur"]["value"] == pytest.approx(1.5)
    assert m["net_return_eur"]["days_used"] == 1
    assert m["bill_saving_eur"]["days_used"] == 2


def test_two_regimes_reported_separately() -> None:
    days = [_day("2026-03-10"), _day("2026-03-20", cash_saving_eur=4.0)]
    m = six_figures(days, _regime)["month"]["by_regime"]
    assert set(m) == {"old", "new"}
    assert m["old"]["bill_saving_eur"]["value"] == 2.0
    assert m["new"]["bill_saving_eur"]["value"] == 4.0


def test_no_days() -> None:
    out = six_figures([], _regime)
    assert out["day"]["value"] is None and out["day"]["reason"]


def test_new_scopes_in_january_use_previous_december_and_year() -> None:
    days = [
        _day("2025-12-31"),
        _day("2025-12-30"),
        _day("2025-06-01"),
        _day("2026-01-02"),
        _day("2026-01-01"),
    ]
    out = six_figures(days, _regime)
    assert out["day"]["to"] == "2026-01-02"
    assert out["yesterday"]["from"] == out["yesterday"]["to"] == "2026-01-01"
    assert out["last_month"]["from"] == "2025-12-30"
    assert out["last_month"]["to"] == "2025-12-31"
    assert out["last_year"]["from"] == "2025-06-01"
    assert out["last_year"]["to"] == "2025-12-31"
    assert out["lifetime"]["from"] == "2025-06-01"
    assert out["lifetime"]["to"] == "2026-01-02"
    block = out["lifetime"]["by_regime"]["old"]
    assert block["days"] == 5
    assert block["bill_saving_eur"]["value"] == 10.0


def test_empty_new_scopes_are_none_with_reason_never_zero() -> None:
    out = six_figures([_day("2026-03-01")], _regime)
    for scope in ("yesterday", "last_month", "last_year"):
        assert out[scope]["value"] is None
        assert out[scope]["reason"]
        assert "by_regime" not in out[scope]
    assert out["lifetime"]["by_regime"]["old"]["days"] == 1
    empty = six_figures([], _regime)
    for scope in ("yesterday", "last_month", "last_year", "lifetime"):
        assert empty[scope]["value"] is None and empty[scope]["reason"]


def test_yesterday_is_calendar_day_before_newest_not_previous_row() -> None:
    out = six_figures([_day("2026-03-05"), _day("2026-03-03")], _regime)
    assert out["yesterday"]["value"] is None
    out = six_figures([_day("2026-03-01"), _day("2026-02-28")], _regime)
    assert out["yesterday"]["from"] == "2026-02-28"
    assert out["last_month"]["to"] == "2026-02-28"
