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
    "feed_in_revenue_eur",
    "battery_loss_eur",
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


def test_feed_in_revenue_and_reason_for_old_rows() -> None:
    new = _day("2026-04-01", export_revenue_eur=1.5)
    old = _day("2026-04-02")
    block = six_figures([new, old], _regime)["day"]["by_regime"]["new"]
    assert block["feed_in_revenue_eur"]["value"] is None  # newest day is old row
    assert "export_revenue_eur" in block["feed_in_revenue_eur"]["reason"]
    life = six_figures([new, old], _regime)["lifetime"]["by_regime"]["new"]
    assert life["feed_in_revenue_eur"]["value"] == 1.5


def test_battery_loss_components_position_and_partial() -> None:
    full = _day(
        "2026-04-01", conversion_loss_eur=0.2, battery_standby_eur=0.1, wear_eur=0.5
    )
    block = six_figures([full], _regime)["day"]["by_regime"]["new"]
    loss = block["battery_loss_eur"]
    assert loss["value"] == pytest.approx(0.8)
    assert loss["basis"] == "informational" and loss["partial"] is False
    pos = {k: v["position"] for k, v in loss["components"].items()}
    assert pos == {
        "conversion_loss_eur": "inside_cash",
        "battery_standby_eur": "inside_cash",
        "wear_eur": "outside_cash",
    }
    missing = _day("2026-04-01", conversion_loss_eur=0.2, wear_eur=0.5)
    loss = six_figures([missing], _regime)["day"]["by_regime"]["new"][
        "battery_loss_eur"
    ]
    assert loss["partial"] is True and loss["value"] == pytest.approx(0.7)
    assert loss["components"]["battery_standby_eur"]["value"] is None
    none = _day("2026-04-01", wear_eur=None)
    loss = six_figures([none], _regime)["day"]["by_regime"]["new"]["battery_loss_eur"]
    assert loss["value"] is None and loss["partial"] is True and loss["reason"]


def test_identity_gross_minus_loss_minus_wear_plus_stored_is_net() -> None:
    days = [
        _day(
            f"2026-04-0{i}",
            cash_saving_eur=2.0,
            conversion_loss_eur=0.2,
            gross_cash_saving_eur=2.2,
            wear_eur=0.5,
            stored_value_eur=0.25,
            net_result_eur=1.75,
            battery_standby_eur=0.1,
        )
        for i in (1, 2, 3)
    ]
    life = six_figures(days, _regime)["lifetime"]["by_regime"]["new"]
    gross = sum(d.gross_cash_saving_eur for d in days)
    loss = sum(d.conversion_loss_eur for d in days)
    wear = life["wear_cost_eur"]["value"]
    stored = life["stored_value_eur"]["value"]
    assert gross - loss - wear + stored == pytest.approx(
        life["battery_benefit_eur"]["value"], abs=0.01
    )
    # The loss figure overlaps bill saving: net return does not change with it.
    assert life["net_return_eur"]["value"] == pytest.approx(
        life["bill_saving_eur"]["value"] - wear, abs=0.01
    )
    without = six_figures(
        [
            FinanceDay(
                **{
                    **d.__dict__,
                    "conversion_loss_eur": None,
                    "battery_standby_eur": None,
                }
            )
            for d in days
        ],
        _regime,
    )["lifetime"]["by_regime"]["new"]
    assert without["net_return_eur"]["value"] == life["net_return_eur"]["value"]


def test_year_boundary_follows_local_date_not_newest_sealed_day() -> None:
    days = [_day("2026-12-30"), _day("2026-12-31"), _day("2026-06-01")]
    out = six_figures(days, _regime, today=date(2027, 1, 1))
    for scope in ("day", "month", "year"):
        assert out[scope]["value"] is None and out[scope]["reason"]
    assert out["yesterday"]["from"] == out["yesterday"]["to"] == "2026-12-31"
    assert out["yesterday"]["by_regime"]["new"]["bill_saving_eur"]["value"] == 2.0
    assert out["last_month"]["from"] == "2026-12-30"
    assert out["last_month"]["to"] == "2026-12-31"
    assert out["last_year"]["from"] == "2026-06-01"
    assert out["last_year"]["to"] == "2026-12-31"
    assert out["last_year"]["by_regime"]["new"]["days"] == 3


def test_yesterday_empty_when_previous_day_not_sealed() -> None:
    out = six_figures([_day("2026-12-30")], _regime, today=date(2027, 1, 1))
    assert out["yesterday"]["value"] is None and out["yesterday"]["reason"]


def test_mid_month_follows_local_date() -> None:
    days = [_day("2026-03-01"), _day("2026-03-09"), _day("2026-02-27")]
    out = six_figures(days, _regime, today=date(2026, 3, 10))
    assert out["yesterday"]["from"] == out["yesterday"]["to"] == "2026-03-09"
    assert out["month"]["from"] == "2026-03-01"
    assert out["month"]["to"] == "2026-03-09"
    assert out["last_month"]["from"] == out["last_month"]["to"] == "2026-02-27"
    assert out["year"]["by_regime"]["old"]["days"] == 3
    assert out["last_year"]["value"] is None


@pytest.mark.parametrize(
    ("today", "yesterday"),
    [(date(2026, 3, 29), "2026-03-28"), (date(2026, 10, 25), "2026-10-24")],
)
def test_dst_change_dates_are_calendar_days(today: date, yesterday: str) -> None:
    days = [_day(yesterday), _day("2026-03-27"), _day("2026-10-23")]
    out = six_figures(days, _regime, today=today)
    assert out["yesterday"]["from"] == out["yesterday"]["to"] == yesterday
    assert out["day"]["value"] is None


def test_local_date_late_evening_utc_is_next_local_day() -> None:
    """23:30Z on 31-12 is already 1-1 in Europe/Amsterdam (not UTC's 31-12)."""
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    local = datetime(2026, 12, 31, 23, 30, tzinfo=UTC).astimezone(
        ZoneInfo("Europe/Amsterdam")
    )
    out = six_figures([_day("2026-12-31")], _regime, today=local.date())
    assert out["year"]["value"] is None
    assert out["yesterday"]["to"] == "2026-12-31"
