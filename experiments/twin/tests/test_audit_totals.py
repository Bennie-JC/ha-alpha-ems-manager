"""Totals per strategy per day, month and year (SYNTHETIC values only)."""

import math

import pandas as pd
import pytest
from twin import audit_totals as at


def _frame(times, soc=None, status="checked"):
    idx = pd.DatetimeIndex(times, tz="Europe/Amsterdam")
    n = len(idx)
    df = pd.DataFrame(
        {
            "status": status,
            "actual_cost_eur": [0.10 + 0.01 * i for i in range(n)],
            "hindsight_cost_eur": [0.05 + 0.01 * i for i in range(n)],
            "selfcons_cost_eur": [0.20 + 0.02 * i for i in range(n)],
        },
        index=idx,
    )
    if soc:
        for name, vals in soc.items():
            df[f"{name}_end_soc_kwh"] = vals
    return df


TIMES = [
    "2026-12-31 23:30",
    "2026-12-31 23:45",
    "2027-01-01 00:00",
    "2027-01-01 00:15",
    "2027-02-01 12:00",
]


def test_month_and_year_equal_sum_of_days_for_every_strategy():
    t = at.strategy_totals(_frame(TIMES))
    for period in ("month", "year"):
        for label, entry in t[period].items():
            for s in at.STRATEGIES:
                days = [
                    d[s]["cost_eur"] for k, d in t["day"].items() if k.startswith(label)
                ]
                assert entry[s]["cost_eur"] == pytest.approx(sum(days), abs=1e-5)


def test_31_december_and_1_january_are_different_years_in_local_time():
    t = at.strategy_totals(_frame(TIMES))
    assert list(t["year"]) == ["2026", "2027"]
    assert t["year"]["2026"]["actual"]["quarters"] == 2
    assert t["year"]["2027"]["actual"]["quarters"] == 3
    assert list(t["month"]) == ["2026-12", "2027-01", "2027-02"]


def test_local_date_not_utc_decides_the_day():
    # 23:30 local on 31 December is 22:30 UTC; 00:00 local on 1 January is 23:00 UTC
    t = at.strategy_totals(_frame(["2026-12-31 23:45", "2027-01-01 00:00"]))
    assert list(t["day"]) == ["2026-12-31", "2027-01-01"]


def test_unequal_end_soc_is_corrected_with_one_valuation():
    n = len(TIMES)
    soc = {
        "actual": [2.0] * n,
        "hindsight": [5.0] * n,
        "selfcons": [1.0] * n,
    }
    t = at.strategy_totals(_frame(TIMES, soc), soc_value_eur_kwh=0.2)
    y = t["year"]["2027"]
    assert y["actual"]["end_soc_kwh"] == 2.0
    assert y["hindsight"]["end_soc_kwh"] == 5.0
    assert y["actual"]["corrected_cost_eur"] == pytest.approx(y["actual"]["cost_eur"])
    assert y["hindsight"]["corrected_cost_eur"] == pytest.approx(
        y["hindsight"]["cost_eur"] + 0.2 * 3.0
    )
    assert y["selfcons"]["corrected_cost_eur"] == pytest.approx(
        y["selfcons"]["cost_eur"] - 0.2 * 1.0
    )


def test_end_soc_is_the_last_quarter_of_the_period():
    n = len(TIMES)
    soc = {s: [float(i) for i in range(n)] for s in at.STRATEGIES}
    t = at.strategy_totals(_frame(TIMES, soc))
    assert t["month"]["2027-01"]["actual"]["end_soc_kwh"] == 3.0
    assert t["year"]["2026"]["actual"]["end_soc_kwh"] == 1.0


def test_without_soc_columns_no_end_soc_is_reported():
    t = at.strategy_totals(_frame(TIMES))
    assert "end_soc_kwh" not in t["year"]["2027"]["actual"]


def test_not_checked_quarters_are_left_out_and_empty_period_is_absent():
    df = _frame(TIMES)
    df.loc[df.index[-1], "status"] = "not_checked"
    df.loc[df.index[-1], "actual_cost_eur"] = math.nan
    t = at.strategy_totals(df)
    assert "2027-02" not in t["month"]
    assert t["year"]["2027"]["actual"]["quarters"] == 2


def test_missing_columns_are_refused():
    with pytest.raises(ValueError, match="lacks columns"):
        at.strategy_totals(_frame(TIMES).drop(columns=["selfcons_cost_eur"]))
