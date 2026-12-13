"""Tests of the rolling forecast-error trend (synthetic data only)."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager.ems.forecast import error_trend as et
from custom_components.alpha_ems_manager.ems.forecast.error_trend import ErrorTrend
from custom_components.alpha_ems_manager.ems.forecast.score import ForecastScore


def fs(mae, bias=None, n=10):
    return ForecastScore(mae, bias, 0.0, 0.0, 0.0, 1.0, n)


NOW = date(2026, 3, 18)  # a Wednesday, ISO week 12


def test_windows_match_hand_calculation():
    t = ErrorTrend()
    t.record("load", "a", date(2026, 3, 18), fs(1.0, 10.0, n=10))
    t.record("load", "a", date(2026, 3, 17), fs(3.0, -10.0, n=30))
    t.record("load", "a", date(2026, 3, 1), fs(5.0, 20.0, n=10))
    s = t.summary(NOW)["quantities"]["load"]["a"]
    assert s["24h"] == {"mae": 1.0, "bias_pct": 10.0, "n": 10}  # latest day only
    # 7 d: (1*10 + 3*30) / 40 = 2.5 ; bias (10*10 - 10*30) / 40 = -5
    assert s["7d"]["mae"] == pytest.approx(2.5)
    assert s["7d"]["bias_pct"] == pytest.approx(-5.0)
    assert s["7d"]["n"] == 40
    # 30 d adds Mar 1: (100 + 50) / 50 = 3.0 ; bias (100 - 300 + 200) / 50 = 0
    assert s["30d"]["mae"] == pytest.approx(3.0)
    assert s["30d"]["bias_pct"] == pytest.approx(0.0)
    assert [w["week"] for w in s["weekly"]] == ["2026-W09", "2026-W12"]
    assert s["weekly"][1]["mae"] == pytest.approx(2.5)


def test_unknown_bias_is_skipped_and_none_when_never_known():
    t = ErrorTrend()
    t.record("pv", "p", NOW, fs(2.0, None, n=4))
    assert t.summary(NOW)["quantities"]["pv"]["p"]["7d"]["bias_pct"] is None
    t.record("pv", "p", NOW, fs(2.0, 8.0, n=4))
    assert t.summary(NOW)["quantities"]["pv"]["p"]["7d"]["bias_pct"] == 8.0


def test_shrinking_error_gives_falling_weekly_trend():
    t = ErrorTrend()
    start = date(2026, 1, 5)  # a Monday
    for week in range(6):
        for d in range(7):
            t.record(
                "load", "a", start + timedelta(days=7 * week + d), fs(2.0 - 0.3 * week)
            )
    weekly = t.summary(start + timedelta(days=41))["quantities"]["load"]["a"]["weekly"]
    maes = [w["mae"] for w in weekly]
    assert len(maes) == 6
    assert maes == sorted(maes, reverse=True) and maes[0] > maes[-1]


def test_keeps_at_most_twelve_weeks_and_bounded_days():
    t = ErrorTrend()
    start = date(2025, 1, 6)
    for i in range(7 * 20):
        t.record("load", "a", start + timedelta(days=i), fs(1.0))
    dump = t.to_dict()["data"]["load"]["a"]
    assert len(dump["weeks"]) == et.MAX_WEEKS
    assert len(dump["days"]) == et.MAX_DAYS
    assert max(dump["days"]) == (start + timedelta(days=139)).isoformat()


def test_forecaster_count_is_bounded():
    t = ErrorTrend()
    for i in range(et.MAX_FORECASTERS + 3):
        t.record("load", f"f{i}", NOW, fs(1.0))
    assert len(t.to_dict()["data"]["load"]) == et.MAX_FORECASTERS


@pytest.mark.parametrize(
    "args",
    [
        ("bogus", "a", fs(1.0)),
        ("load", "", fs(1.0)),
        ("load", "a", fs(float("nan"))),
        ("load", "a", fs(1.0, n=0)),
        ("load", "a", fs(-1.0)),
    ],
)
def test_bad_input_is_ignored(args):
    t = ErrorTrend()
    assert t.record(args[0], args[1], NOW, args[2]) is False
    assert t.to_dict()["data"] == {}


def test_score_is_used_as_given_not_recomputed():
    t = ErrorTrend()
    with patch("custom_components.alpha_ems_manager.ems.forecast.score.score") as spy:
        t.record("load", "a", NOW, fs(4.25, 7.5, n=8))
    spy.assert_not_called()
    view = t.summary(NOW)["quantities"]["load"]["a"]["24h"]
    assert view == {"mae": 4.25, "bias_pct": 7.5, "n": 8}


def test_active_id_and_datetime_now():
    t = ErrorTrend()
    t.record("cop", "c", NOW, fs(0.1))
    t.set_active("cop", "c")
    t.set_active("nope", "x")
    out = t.summary(datetime(2026, 3, 18, 9, 0))
    assert out["active"] == {"cop": "c"}
    assert "cop" in out["quantities"]


def test_round_trip_is_json_safe_and_equal():
    t = ErrorTrend()
    t.record("load", "a", NOW, fs(1.5, 2.0, n=5))
    t.set_active("load", "a")
    raw = json.loads(json.dumps(t.to_dict()))
    assert ErrorTrend.from_dict(raw).to_dict() == t.to_dict()


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "x",
        [],
        {"v": 2},
        {"v": 1, "data": {"load": {"a": {"days": {"not-a-date": [1, 1, 0, 0]}}}}},
        {"v": 1, "data": {"load": {"a": {"days": {"2026-03-01": [1, "x", 0, 0]}}}}},
        {"v": 1, "data": {"load": {"a": {"weeks": {"2026-W99": [1, 1, 0, 0]}}}}},
        {"v": 1, "data": {"load": {"a": {"days": {"2026-03-01": [0, 1, 0, 0]}}}}},
        {
            "v": 1,
            "data": {"load": {"a": {"days": {"2026-03-01": [1, float("nan"), 0, 0]}}}},
        },
    ],
)
def test_corrupt_payload_resets_to_empty(raw):
    t = ErrorTrend.from_dict(raw)
    assert t.to_dict()["data"] == {}
    assert t.summary(NOW)["quantities"] == {}


def test_oversized_payload_is_pruned_on_load():
    days = {
        (date(2026, 1, 1) + timedelta(days=i)).isoformat(): [1.0, 1.0, 0.0, 0.0]
        for i in range(100)
    }
    t = ErrorTrend.from_dict({"v": 1, "data": {"load": {"a": {"days": days}}}})
    assert len(t.to_dict()["data"]["load"]["a"]["days"]) == et.MAX_DAYS


def test_no_homeassistant_import():
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(et))
    names = [
        n.module if isinstance(n, ast.ImportFrom) else a.name
        for n in ast.walk(tree)
        for a in (n.names if isinstance(n, ast.Import) else [None])
        if isinstance(n, (ast.Import, ast.ImportFrom))
    ]
    assert not any(str(x).startswith("homeassistant") for x in names)
