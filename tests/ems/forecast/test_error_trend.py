"""Tests of the rolling forecast-error trend (synthetic data only)."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager.ems.forecast import error_trend as et
from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
    MAX_DAYS,
    ErrorTrend,
)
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
    assert s["24h"] == {
        "mae": 1.0,
        "bias_pct": 10.0,
        "n": 10,
        "wape_pct": None,
        "days": 1,
        "span_days": 1,
        "days_excluded_other_basis": 0,
    }  # latest day only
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
    assert view == {
        "mae": 4.25,
        "bias_pct": 7.5,
        "n": 8,
        "wape_pct": None,
        "days": 1,
        "span_days": 1,
        "days_excluded_other_basis": 0,
    }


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


# --- bounded bias correction ------------------------------------------------


def _regret(execution, forecast, model, split="computed"):
    return {
        "split": split,
        "components": {
            "execution": {"value": execution},
            "forecast": {"value": forecast},
            "model_threshold": {"value": model},
        },
    }


def _run(state, quantity, bias, days, start=date(2026, 3, 1), eligible=True):
    for i in range(days):
        state.step_day(quantity, start + timedelta(days=i), eligible, bias)
    return state.items[quantity]


def test_gate_needs_forecast_to_dominate_and_a_computed_split():
    assert et.forecast_day_eligible(_regret(0.1, 1.0, 0.2))
    assert not et.forecast_day_eligible(_regret(1.0, 0.5, 0.1))  # execution
    assert not et.forecast_day_eligible(_regret(0.1, 0.2, 1.0))  # model/threshold
    assert not et.forecast_day_eligible(_regret(0.3, 0.3, 0.3))  # tie, below share
    assert not et.forecast_day_eligible(_regret(1.0, 1.0, 0.0))  # tie is no dominance
    assert not et.forecast_day_eligible(_regret(0.1, 1.0, 0.2, split="unavailable"))
    assert not et.forecast_day_eligible(None)
    assert not et.forecast_day_eligible(_regret(0.1, None, 0.2))


def test_below_minimum_evidence_nothing_applies():
    s = et.BiasCorrectionState()
    item = _run(s, "load", 10.0, et.BIAS_MIN_EVIDENCE_DAYS - 1)
    assert item.factor == 1.0
    assert s.effective("load", date(2026, 3, 10)) == (
        1.0,
        et.BIAS_INSUFFICIENT,
        "below_minimum_evidence",
    )


def test_flex_basis_reports_its_own_reason_only_below_minimum_evidence():
    s = et.BiasCorrectionState()
    item = _run(s, "load", 10.0, et.BIAS_MIN_EVIDENCE_DAYS - 1)
    day = date(2026, 3, 10)
    assert item.effective(day, flex_basis=True) == (
        1.0,
        et.BIAS_INSUFFICIENT,
        "not_applied_by_design",
    )
    assert item.effective(day) == (1.0, et.BIAS_INSUFFICIENT, "below_minimum_evidence")
    # Enough evidence: the flag changes nothing.
    full = _run(et.BiasCorrectionState(), "load", 10.0, et.BIAS_MIN_EVIDENCE_DAYS + 3)
    assert full.effective(day, flex_basis=True) == full.effective(day)
    # Only the load item receives the flag in diagnostics; the apply path never does.
    out = s.diagnostics(day, flex_load=True)
    assert out["load"]["reason"] == "not_applied_by_design"
    assert out["load"]["applied_factor"] == 1.0
    assert out["load"]["evidence_block"] == "bias_evidence"
    assert "Not applied by design" in out["load"]["note"]
    assert "evidence_block" not in out["pv"]
    assert out["pv"]["reason"] == "below_minimum_evidence"
    assert s.diagnostics(day)["load"]["reason"] == "below_minimum_evidence"
    assert s.effective("load", day)[2] == "below_minimum_evidence"


def test_each_quantity_moves_by_its_own_signed_bounded_step():
    s = et.BiasCorrectionState()
    n = et.BIAS_MIN_EVIDENCE_DAYS + 3
    for i in range(n):
        day = date(2026, 3, 1) + timedelta(days=i)
        s.step_day("load", day, True, 10.0)  # over-forecast: factor goes down
        s.step_day("pv", day, True, -5.0)  # under-forecast: factor goes up
    load, pv = s.items["load"].factor, s.items["pv"].factor
    assert load == pytest.approx(1 - 4 * et.BIAS_MAX_STEP)  # first 4 days no move
    assert pv == pytest.approx(1 + 4 * et.BIAS_MAX_STEP)
    assert load < 1.0 < pv


def test_factor_converges_to_target_and_never_passes_the_hard_bound():
    s = et.BiasCorrectionState()
    _run(s, "load", 10.0, 60)  # target 1/1.1 = 0.909
    assert s.items["load"].factor == pytest.approx(1 / 1.1, abs=et.BIAS_DEADBAND)
    t = et.BiasCorrectionState()
    _run(t, "load", 90.0, 80)  # target far outside the bound
    assert t.items["load"].factor == pytest.approx(1 - et.BIAS_MAX_DEVIATION)


def test_a_one_day_outlier_moves_at_most_one_step():
    s = et.BiasCorrectionState()
    _run(s, "load", 0.0, et.BIAS_MIN_EVIDENCE_DAYS)
    s.step_day("load", date(2026, 3, 20), True, 80.0)
    assert s.items["load"].factor == pytest.approx(1 - et.BIAS_MAX_STEP)


def test_a_direction_change_needs_two_consecutive_days():
    s = et.BiasCorrectionState()
    _run(s, "load", 10.0, 10)  # factor moving down
    low = s.items["load"].factor
    d = date(2026, 3, 11)
    s.step_day("load", d, True, -10.0)  # first opposite day: only pending
    assert s.items["load"].factor == low
    s.step_day("load", d + timedelta(days=2), True, -10.0)  # not consecutive
    assert s.items["load"].factor == low
    s.step_day("load", d + timedelta(days=3), True, -10.0)  # consecutive
    assert s.items["load"].factor == pytest.approx(low + et.BIAS_MAX_STEP)


def test_ineligible_or_unscored_days_move_nothing_and_a_day_counts_once():
    s = et.BiasCorrectionState()
    _run(s, "load", 10.0, 10, eligible=False)
    assert s.items["load"] == et.BiasCorrection(last_day="2026-03-10")
    s.step_day("pv", date(2026, 3, 1), True, None)  # no scored day
    assert s.items["pv"].evidence_days == 0
    first = s.step_day("load", date(2026, 3, 10), True, 10.0)  # replayed day
    assert first is False


def test_correction_expires_without_fresh_evidence_and_reset_clears():
    s = et.BiasCorrectionState()
    _run(s, "load", 10.0, 10)
    last = date(2026, 3, 10)
    factor, source, _ = s.effective("load", last)
    assert source == et.BIAS_SOURCE and factor < 1.0
    late = last + timedelta(days=et.BIAS_TTL_DAYS + 1)
    assert s.effective("load", late) == (1.0, et.BIAS_INSUFFICIENT, "expired")
    _run(s, "pv", -5.0, 10)
    assert s.reset("load") == ["load"]
    assert s.items["load"] == et.BiasCorrection() and s.items["pv"].factor > 1.0
    assert s.reset("all") == ["load", "pv"]
    with pytest.raises(ValueError, match="cop"):
        s.reset("cop")


def test_state_round_trips_and_corrupt_payloads_are_neutral():
    s = et.BiasCorrectionState()
    _run(s, "load", 10.0, 10)
    again = et.BiasCorrectionState.from_dict(json.loads(json.dumps(s.to_dict())))
    assert again.items == s.items
    assert et.BiasCorrectionState.from_dict("x").items["load"].factor == 1.0
    assert et.BiasCorrection.from_dict({"factor": "nan"}) == et.BiasCorrection()
    assert et.BiasCorrection.from_dict({"factor": 9.0}).factor == 1.15  # bounded
    assert et.BiasCorrection.from_dict({"factor": 1.0, "last_day": "x"}) == (
        et.BiasCorrection()
    )


def test_apply_bias_factor_scales_all_percentiles_only():
    from datetime import UTC

    from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries

    t0 = datetime(2026, 3, 1, tzinfo=UTC)
    series = ForecastSeries(t0, t0, 15, (1.0, 1.0), (2.0, 2.0), (3.0, 3.0))
    out = et.apply_bias_factor(series, 0.5)
    assert out.p10 == (0.5, 0.5) and out.p50 == (1.0, 1.0) and out.p90 == (1.5, 1.5)
    assert out.start == series.start
    assert et.apply_bias_factor(series, 1.0) is series


def _fill(days: int, gap_after: int | None = None) -> dict:
    t = ErrorTrend()
    for i in range(days):
        offset = i + (3 if gap_after is not None and i >= gap_after else 0)
        t.record("load", "a", NOW - timedelta(days=offset), fs(1.0, 5.0, n=96))
    return t.summary(NOW)["quantities"]["load"]["a"]


def test_two_days_report_days_2_in_both_windows():
    s = _fill(2)
    assert s["7d"]["days"] == 2 and s["30d"]["days"] == 2
    assert s["7d"]["n"] == 192  # days, not quarters


def test_ten_days_split_between_7d_and_30d():
    s = _fill(10)
    assert s["7d"]["days"] == 7 and s["30d"]["days"] == 10
    assert s["7d"]["span_days"] == 7 and s["30d"]["span_days"] == 10


def test_span_days_counts_a_gap():
    # stored: today, today-1, then today-5, today-6 (gap of three days)
    s = _fill(4, gap_after=2)
    assert s["7d"]["days"] == 4
    assert s["7d"]["span_days"] == 7


def _sc(n, actual, mae=1.0, bias=10.0):
    from custom_components.alpha_ems_manager.ems.forecast.score import ForecastScore

    return ForecastScore(mae, bias, 0, 0, 0, 1.0, n, actual)


def test_trend_keeps_actual_sum_and_wape() -> None:
    t = ErrorTrend()
    assert t.record("load", "a", date(2026, 3, 1), _sc(4, 8.0, mae=1.0))
    view = t.summary(date(2026, 3, 1))["quantities"]["load"]["a"]["24h"]
    assert view["wape_pct"] == pytest.approx(50.0)
    assert t.day_actuals("load", "a") == [(date(2026, 3, 1), 4, 8.0, 4)]
    back = ErrorTrend.from_dict(t.to_dict())
    assert back.to_dict() == t.to_dict()


def test_old_four_slot_bucket_loads_without_wape_and_mixed_window_is_none() -> None:
    t = ErrorTrend()
    t.record("load", "a", date(2026, 3, 2), _sc(4, 8.0))
    raw = t.to_dict()
    ent = raw["data"]["load"]["a"]
    ent["days"]["2026-03-01"] = [4.0, 4.0, 40.0, 4.0]
    ent["weeks"]["2026-W09"] = [4.0, 4.0, 40.0, 4.0]
    back = ErrorTrend.from_dict(raw)
    old = back.day_actuals("load", "a")[0]
    assert old == (date(2026, 3, 1), 4, 0.0, 0)
    s = back.summary(date(2026, 3, 2))["quantities"]["load"]["a"]
    assert s["7d"]["wape_pct"] is None and s["7d"]["n"] == 8
    assert s["7d"]["mae"] == 1.0 and s["7d"]["bias_pct"] == pytest.approx(10.0)
    only_old = ErrorTrend.from_dict(
        {
            "v": 1,
            "active": {},
            "data": {
                "load": {
                    "a": {"days": {"2026-03-01": [4.0, 4.0, 40.0, 4.0]}, "weeks": {}}
                }
            },
        }
    )
    v = only_old.summary(date(2026, 3, 1))["quantities"]["load"]["a"]["24h"]
    assert v["wape_pct"] is None and v["bias_pct"] == pytest.approx(10.0)


def test_actual_slots_stay_bounded_by_max_days_and_missing_actual_is_none() -> None:
    t = ErrorTrend()
    for i in range(40):
        t.record("load", "a", date(2026, 1, 1) + timedelta(days=i), _sc(2, 3.0))
    assert len(t.day_actuals("load", "a")) == MAX_DAYS
    t.record("pv", "p", date(2026, 3, 1), _sc(2, None))
    assert t.day_actuals("pv", "p") == [(date(2026, 3, 1), 2, 0.0, 0)]
    v = t.summary(date(2026, 3, 1))["quantities"]["pv"]["p"]["24h"]
    assert v["wape_pct"] is None


def test_actual_sums_leave_bias_figures_and_applied_factor_unchanged() -> None:
    """Control is untouched: the same scores with and without an actual sum."""

    def run(actual):
        t = ErrorTrend()
        s = et.BiasCorrectionState()
        for i in range(et.BIAS_MIN_EVIDENCE_DAYS + 3):
            day = date(2026, 3, 1) + timedelta(days=i)
            t.record("load", "a", day, _sc(4, actual, mae=1.0, bias=10.0))
            s.step_day("load", day, True, t.day_bias("load", "a", day))
        today = date(2026, 3, 1) + timedelta(days=et.BIAS_MIN_EVIDENCE_DAYS + 2)
        return t.day_biases("load", "a"), s.diagnostics(today)

    assert run(8.0) == run(None)


def test_flex_note_is_exact_and_factor_stays_one():
    from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
        FLEX_BASIS_NOTE,
        BiasCorrectionState,
    )

    out = BiasCorrectionState().diagnostics(date(2026, 1, 1), flex_load=True)
    assert out["load"]["note"] == FLEX_BASIS_NOTE
    assert FLEX_BASIS_NOTE.startswith("Not applied by design (flex route): ")
    assert out["load"]["applied_factor"] == 1.0
    plain = BiasCorrectionState().diagnostics(date(2026, 1, 1))
    assert plain["load"]["reason"] == "below_minimum_evidence"
    assert "note" not in plain["load"]


# --- basis tag per day (P-2635) ---------------------------------------------


def _mixed(basis_new="flex_v2"):
    """3 legacy days (bias +50) then 4 tagged days (bias -10), ending at NOW."""
    t = ErrorTrend()
    for back in range(6, 3, -1):
        t.record("load", "a", NOW - timedelta(days=back), fs(2.0, 50.0, n=10))
    for back in range(3, -1, -1):
        t.record(
            "load", "a", NOW - timedelta(days=back), fs(1.0, -10.0, n=10), basis_new
        )
    return t


def test_tag_is_stored_per_day_and_untagged_reads_as_legacy():
    t = ErrorTrend()
    t.record("load", "a", NOW, fs(1.0), basis="flex_v2")
    t.record("load", "a", NOW - timedelta(days=1), fs(1.0))
    assert t.to_dict()["basis"] == {"load": {"a": {"2026-03-18": "flex_v2"}}}
    # newest day is flex_v2, so the untagged (legacy) day is excluded
    assert t.summary(NOW)["quantities"]["load"]["a"]["7d"]["days"] == 1
    assert (
        t.summary(NOW)["quantities"]["load"]["a"]["7d"]["days_excluded_other_basis"]
        == 1
    )


def test_payload_without_basis_loads_as_legacy_with_v1():
    t = ErrorTrend()
    t.record("load", "a", NOW, fs(1.0))
    raw = t.to_dict()
    assert raw["v"] == 1 and "basis" not in raw
    back = ErrorTrend.from_dict(json.loads(json.dumps(raw)))
    view = back.summary(NOW)["quantities"]["load"]["a"]["7d"]
    assert view["days"] == 1 and view["days_excluded_other_basis"] == 0
    back.record("load", "a", NOW + timedelta(days=1), fs(1.0), basis="x")
    assert (
        back.summary(NOW + timedelta(days=1))["quantities"]["load"]["a"]["7d"][
            "days_excluded_other_basis"
        ]
        == 1
    )


def test_previous_reader_gate_ignores_basis_key_and_windows_match():
    t = _mixed()
    raw = json.loads(json.dumps(t.to_dict()))
    assert raw["v"] == 1 and "basis" in raw
    stripped = {k: v for k, v in raw.items() if k != "basis"}
    old = ErrorTrend.from_dict(stripped)  # the unchanged v == 1 gate
    assert old.to_dict()["data"] == raw["data"]  # days and weeks intact
    # without the tags every day is legacy: windows pool all seven days
    assert old.summary(NOW)["quantities"]["load"]["a"]["7d"]["days"] == 7
    assert (
        old.summary(NOW)["quantities"]["load"]["a"]["weekly"]
        == t.summary(NOW)["quantities"]["load"]["a"]["weekly"]
    )


def test_seven_day_view_uses_only_the_current_basis():
    s = _mixed().summary(NOW)["quantities"]["load"]["a"]
    only = ErrorTrend()
    for back in range(3, -1, -1):
        only.record("load", "a", NOW - timedelta(days=back), fs(1.0, -10.0, n=10))
    ref = only.summary(NOW)["quantities"]["load"]["a"]["7d"]
    assert s["7d"]["mae"] == pytest.approx(ref["mae"])
    assert s["7d"]["bias_pct"] == pytest.approx(ref["bias_pct"]) == -10.0
    assert s["7d"]["n"] == ref["n"] == 40
    assert s["7d"]["days"] == 4 and s["7d"]["days_excluded_other_basis"] == 3
    assert s["30d"]["days_excluded_other_basis"] == 3
    assert s["24h"]["days_excluded_other_basis"] == 0


def test_round_trip_keeps_tags_and_malformed_basis_keeps_data():
    t = _mixed()
    raw = json.loads(json.dumps(t.to_dict()))
    assert ErrorTrend.from_dict(raw).to_dict() == t.to_dict()
    for bad in (
        "junk",
        {"load": {"a": {"2026-03-18": 5}}},
        {"load": {"a": {"not-a-day": "x"}}},
        {"load": {"a": 7}},
    ):
        broken = {**raw, "basis": bad}
        back = ErrorTrend.from_dict(broken)
        assert back.to_dict()["data"] == raw["data"]
        assert "basis" not in back.to_dict()


def test_weekly_list_is_the_same_with_and_without_tags():
    tagged = _mixed().summary(NOW)["quantities"]["load"]["a"]["weekly"]
    plain = ErrorTrend()
    for back in range(6, 3, -1):
        plain.record("load", "a", NOW - timedelta(days=back), fs(2.0, 50.0, n=10))
    for back in range(3, -1, -1):
        plain.record("load", "a", NOW - timedelta(days=back), fs(1.0, -10.0, n=10))
    assert tagged == plain.summary(NOW)["quantities"]["load"]["a"]["weekly"]


def test_tags_are_pruned_with_their_days():
    t = ErrorTrend()
    for back in range(MAX_DAYS + 5):
        t.record("load", "a", NOW - timedelta(days=back), fs(1.0), basis="b")
    assert len(t.to_dict()["basis"]["load"]["a"]) == MAX_DAYS
    assert set(t.to_dict()["basis"]["load"]["a"]) == set(
        t.to_dict()["data"]["load"]["a"]["days"]
    )
