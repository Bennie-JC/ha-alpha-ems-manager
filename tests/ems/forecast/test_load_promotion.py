"""Tests for the pure load-model promotion status (synthetic numbers only)."""

from __future__ import annotations

import math
from datetime import date, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.forecast import load_promotion as lp
from custom_components.alpha_ems_manager.ems.forecast.load_promotion import (
    promotion_status,
    promotion_thresholds,
)

TODAY = date(2026, 6, 30)


def rec(offset, champ=1.0, chal=0.9, cb=2.0, hb=2.0, n=10):
    """Record ``offset`` days before TODAY."""
    return {
        "day": (TODAY - timedelta(days=offset)).isoformat(),
        "champion_mae_kwh": champ,
        "challenger_mae_kwh": chal,
        "champion_bias_pct": cb,
        "challenger_bias_pct": hb,
        "n": n,
    }


def window(days=14, **kw):
    return [rec(i, **kw) for i in range(days)]


def test_met():
    s = promotion_status(window(), TODAY)
    assert s["criterion_met"] is True
    assert s["reason"] == "met"
    assert s["days"] == 14
    assert s["days_better"] == 14
    assert s["mae_gain_pct"] == pytest.approx(10.0)
    assert s["thresholds"] == promotion_thresholds()


@pytest.mark.parametrize(
    ("kw", "reason"),
    [
        ({"hb": 10.5}, "challenger_bias_too_high"),
        ({"hb": -10.5}, "challenger_bias_too_high"),
        ({"hb": 5.0, "cb": 2.0}, "bias_worse_than_champion"),
        ({"chal": 0.97}, "mae_gain_too_small"),
        ({"champ": 0.0, "chal": 0.0}, "mae_gain_too_small"),
    ],
)
def test_reasons(kw, reason):
    s = promotion_status(window(**kw), TODAY)
    assert s["reason"] == reason
    assert s["criterion_met"] is False


def test_too_few_days_better():
    recs = window()
    # 5 days clearly worse, 9 better: pooled gain still above 5 %.
    for r in recs[:5]:
        r["challenger_mae_kwh"] = 1.05
    for r in recs[5:]:
        r["challenger_mae_kwh"] = 0.5
    s = promotion_status(recs, TODAY)
    assert s["days_better"] == 9
    assert s["reason"] == "too_few_days_better"


def test_days_better_boundary():
    recs = window(chal=0.5)
    for r in recs[:4]:
        r["challenger_mae_kwh"] = 1.0  # equal is not better
    s = promotion_status(recs, TODAY)
    assert s["days_better"] == 10
    assert s["reason"] == "met"


@pytest.mark.parametrize(
    ("kw", "reason"),
    [
        ({"hb": 10.0, "cb": 10.0}, "met"),
        ({"hb": 10.01, "cb": 10.0}, "challenger_bias_too_high"),
        ({"hb": 4.0, "cb": 2.0}, "met"),
        ({"hb": 4.01, "cb": 2.0}, "bias_worse_than_champion"),
        ({"chal": 0.95}, "met"),
        ({"chal": 0.951}, "mae_gain_too_small"),
    ],
)
def test_threshold_boundaries(kw, reason):
    assert promotion_status(window(**kw), TODAY)["reason"] == reason


def test_fewer_than_14_days_collecting():
    s = promotion_status(window(13), TODAY)
    assert s["reason"] == "collecting_days"
    assert s["days"] == 13
    assert s["criterion_met"] is False


def test_gap_restarts_run():
    recs = [r for r in window(20) if r["day"] != rec(5)["day"]]
    s = promotion_status(recs, TODAY)
    assert s["reason"] == "collecting_days"
    assert s["days"] == 5


def test_null_bias_shortens_run():
    recs = window(20)
    recs[3]["challenger_bias_pct"] = None
    s = promotion_status(recs, TODAY)
    assert s["reason"] == "collecting_days"
    assert s["days"] == 3


def test_stale_newest_record():
    recs = [rec(i) for i in range(3, 17)]
    assert promotion_status(recs, TODAY)["reason"] == "collecting_days"
    recs = [rec(i) for i in range(2, 16)]
    assert promotion_status(recs, TODAY)["reason"] == "met"


def test_run_capped_at_window():
    s = promotion_status(window(20), TODAY)
    assert s["days"] == 14


def test_pooled_values_weight_by_n():
    recs = window()
    recs[0].update(challenger_mae_kwh=2.0, n=1000)  # heavy, bad day
    for r in recs[1:]:
        r["n"] = 1
    s = promotion_status(recs, TODAY)
    assert s["challenger_mae"] == pytest.approx((2000 + 13 * 0.9) / 1013)
    assert s["champion_mae"] == pytest.approx(1.0)
    assert s["reason"] == "mae_gain_too_small"


def test_pooled_bias_weighted():
    recs = window(hb=0.0, cb=0.0)
    recs[0].update(challenger_bias_pct=20.0, n=1000)
    s = promotion_status(recs, TODAY)
    assert s["challenger_bias"] == pytest.approx(20000 / 1130)
    assert s["reason"] == "challenger_bias_too_high"


def test_not_latching():
    good = window()
    assert promotion_status(good, TODAY)["criterion_met"] is True
    later = TODAY + timedelta(days=1)
    bad = [*good, rec(-1, chal=2.0, n=100000)]
    s = promotion_status(bad, later)
    assert s["criterion_met"] is False
    assert s["reason"] == "mae_gain_too_small"


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {},
        "x",
        42,
        [None, 3, "a", {"day": "nope"}],
        [rec(0, champ=math.nan)],
        [rec(0, chal=None)],
        [rec(0, hb=math.nan)],
        [rec(0, n=None)],
    ],
)
def test_malformed_records_never_raise(bad):
    s = promotion_status(bad, TODAY)
    assert s["reason"] == "collecting_days"
    assert s["criterion_met"] is False


@pytest.mark.parametrize("today", [None, "2026-06-30", 5])
def test_malformed_today(today):
    assert promotion_status(window(), today)["reason"] == "collecting_days"


def test_nan_record_in_window_skipped():
    recs = window(20)
    recs[2]["champion_mae_kwh"] = math.nan
    assert promotion_status(recs, TODAY)["days"] == 2


def test_constants_echoed():
    t = promotion_thresholds()
    assert t["min_days"] == lp.PROMOTION_MIN_DAYS == 14
    assert t["max_bias_pct"] == 10.0
