"""Tests for the daily load-forecast scorer feeding the challenger gate."""

from __future__ import annotations

import ast
import copy
import math
from datetime import date, timedelta
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.forecast.challenger import (
    MIN_SCORED_STEPS,
    read_gate,
)
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems_runtime import load_challenge as lc
from custom_components.alpha_ems_manager.ems_runtime.load_challenge import (
    LoadScoreDay,
    advance_gate,
)

D0 = date(2026, 1, 1)


def make_day(i, n=96, champ_err=0.2, chall_err=0.1):
    acc = LoadScoreDay(D0 + timedelta(days=i))
    for q in range(n):
        y = 0.3 + 0.01 * (q % 7)
        acc.add(y, y + champ_err, y - chall_err)
    return acc


def test_better_challenger_extends_streak_worse_resets():
    state = LearnedState()
    for i in range(3):
        state = advance_gate(state, make_day(i))
    assert read_gate(state)["streak"] == 3
    state = advance_gate(state, make_day(3, champ_err=0.1, chall_err=0.3))
    assert read_gate(state)["streak"] == 0


def _state_with_streak(days=3):
    state = LearnedState(extra={"future": {"q": [1]}})
    for i in range(days):
        state = advance_gate(state, make_day(i))
    assert read_gate(state)["streak"] == days
    return state


def test_too_few_quarters_leave_the_whole_state_unchanged():
    state = _state_with_streak()
    before = copy.deepcopy(state)
    for n in (0, 5, MIN_SCORED_STEPS - 1):
        assert advance_gate(state, make_day(3, n=n)) == before
    # Sanity: exactly MIN_SCORED_STEPS quarters does advance the gate.
    assert (
        read_gate(advance_gate(state, make_day(3, n=MIN_SCORED_STEPS)))["streak"] == 4
    )


def test_too_few_valid_quarters_after_nan_leave_state_unchanged():
    state = _state_with_streak()
    acc = make_day(3, n=MIN_SCORED_STEPS)
    acc.add(math.nan, 1.0, 1.0)
    acc.actual[0] = math.nan  # leaves MIN_SCORED_STEPS - 1 valid quarters
    assert advance_gate(state, acc) == state


def test_nan_quarters_are_excluded_from_both_scores():
    acc = make_day(0, n=MIN_SCORED_STEPS)
    acc.add(math.nan, 1.0, 1.0)
    acc.add(1.0, math.nan, 1.0)
    di = acc.to_daily_input()
    assert di.champion_n == di.challenger_n == MIN_SCORED_STEPS


def test_causality_later_data_does_not_change_an_earlier_day():
    early = make_day(0)
    alone = early.to_daily_input()
    state_alone = advance_gate(LearnedState(), early)
    # Later days with wildly different actuals live in separate accumulators.
    later = make_day(1)
    later.actual = [v * 50 for v in later.actual]
    advance_gate(state_alone, later)
    assert early.to_daily_input() == alone
    assert advance_gate(LearnedState(), make_day(0)) == state_alone
    # The score depends on the day's own lists only: changing one quarter's
    # actual changes this day's score, nothing outside it can.
    changed = make_day(0)
    changed.actual[10] += 1.0
    assert changed.to_daily_input() != alone


def test_bias_passed_and_split_day_is_not_recorded():
    acc = make_day(0, champ_err=0.2, chall_err=0.1)
    di = acc.to_daily_input()
    s_champ, s_chall = acc.scores()
    assert di.champion_bias_pct == s_champ.bias_pct is not None
    assert di.challenger_bias_pct == s_chall.bias_pct is not None
    assert di.record is True
    split = make_day(0, champ_err=0.2, chall_err=0.1)
    split.split = True
    sd = split.to_daily_input()
    assert sd.record is False
    assert (sd.champion_mae_kwh, sd.challenger_mae_kwh, sd.champion_n) == (
        di.champion_mae_kwh,
        di.challenger_mae_kwh,
        di.champion_n,
    )
    state = LearnedState.from_dict({"version": 2})
    g = read_gate(advance_gate(state, split))
    assert g["streak"] == 1 and g["recent"] == []
    g = read_gate(advance_gate(state, acc))
    assert g["recent"][0]["day"] == "2026-01-01"


def test_ragged_or_empty_gives_no_input():
    acc = LoadScoreDay(D0)
    assert acc.to_daily_input() is None
    acc.actual.append(1.0)
    assert acc.to_daily_input() is None


def test_unknown_extra_keys_survive_and_state_is_not_mutated():
    state = LearnedState(extra={"future": {"q": [1]}})
    new = advance_gate(state, make_day(0))
    assert new.extra["future"] == {"q": [1]}
    assert "challenger" not in state.extra


def test_accumulator_round_trip_is_json_safe():
    acc = make_day(0, n=4)
    assert LoadScoreDay.from_dict(acc.to_dict()) == acc


def test_no_homeassistant_import():
    tree = ast.parse(Path(lc.__file__).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert not any(a.name.split(".")[0] == "homeassistant" for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert (node.module or "").split(".")[0] != "homeassistant"


def test_record_trend_uses_the_gate_scores_and_the_same_minimum():
    from custom_components.alpha_ems_manager.ems.forecast.error_trend import ErrorTrend

    acc = make_day(0, champ_err=0.2, chall_err=0.1)
    trend = ErrorTrend()
    assert lc.record_trend(trend, acc) is True
    s = trend.summary(acc.day)["quantities"]["load"]
    assert s["load_champion"]["24h"]["mae"] == pytest.approx(0.2)
    assert s["load_challenger"]["24h"]["mae"] == pytest.approx(0.1)
    gate_input = acc.to_daily_input()
    assert gate_input.champion_mae_kwh == pytest.approx(
        s["load_champion"]["24h"]["mae"]
    )
    short = make_day(1, n=3)
    assert lc.record_trend(ErrorTrend(), short) is False
    assert lc.record_trend(ErrorTrend(), lc.LoadScoreDay(date(2026, 1, 1))) is False


# --- champion-only trend scoring (issue #2288) ---------------------------------


def _trend_coord(with_challenger: bool):
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Europe/Amsterdam")
    coord = SimpleNamespace(
        ems_learned=LearnedState(),
        forecast_error_trend=None,
        runtime_store=None,
        evidence_store=None,
        ems_store=None,
        _ems_issued_champion={},
        _ems_issued_challenger={},
        _ems_issued_pv={},
    )
    starts = [
        (datetime(2026, 6, 1, tzinfo=tz) + timedelta(minutes=15 * i)).astimezone(UTC)
        for i in range(96 * 3)
    ]
    for s in starts:
        coord._ems_issued_champion[s] = 0.3
        coord._ems_issued_pv[s] = 0.3
        if with_challenger:
            coord._ems_issued_challenger[s] = 0.28
    return coord, starts, tz


def _feed_load(coord, starts, tz):
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.ems_runtime import learned

    for s in starts:
        learned._score_quarter(coord, SimpleNamespace(start_utc=s), 0.25, tz)


def _load_days(coord):
    entry = coord.forecast_error_trend.to_dict()["data"]["load"]
    return entry


def test_champion_without_challenger_records_one_sample_per_closed_day():
    """AC-1: no challenger, champion + actuals -> one trend sample per closed day."""
    coord, starts, tz = _trend_coord(with_challenger=False)
    _feed_load(coord, starts, tz)
    entry = _load_days(coord)
    assert set(entry) == {"load_champion"}  # no challenger series invented
    days = entry["load_champion"]["days"]
    assert sorted(days) == ["2026-06-01", "2026-06-02"]  # third day still open
    assert all(row[0] == 96.0 for row in days.values())
    assert coord.forecast_error_trend.to_dict()["active"]["load"] == "load_champion"


def test_champion_only_scoring_leaves_the_gate_untouched():
    """AC-2/AC-5: no challenger -> no gate accumulator, no promotion state change."""
    coord, starts, tz = _trend_coord(with_challenger=False)
    before = coord.ems_learned
    _feed_load(coord, starts, tz)
    assert "load_score_day" not in coord.ems_learned.extra
    gate_keys = set(coord.ems_learned.extra) - {"load_trend_day"}
    assert gate_keys == set(before.extra)
    assert coord.ems_learned.load == before.load


def test_with_challenger_the_gate_path_still_records_both_and_not_twice():
    coord, starts, tz = _trend_coord(with_challenger=True)
    _feed_load(coord, starts, tz)
    entry = _load_days(coord)
    assert set(entry) == {"load_champion", "load_challenger"}
    assert entry["load_champion"]["days"]["2026-06-01"][0] == 96.0
    assert "load_trend_day" not in coord.ems_learned.extra


def test_reliability_window_available_after_one_closed_day():
    """AC-4: 96 samples in the 7d window make the reliability value available."""
    from custom_components.alpha_ems_manager import sensor

    coord, starts, tz = _trend_coord(with_challenger=False)
    _feed_load(coord, starts, tz)
    summary = coord.forecast_error_trend.summary(
        __import__("datetime").datetime(2026, 6, 3, 12, tzinfo=tz)
    )
    window = summary["quantities"]["load"]["load_champion"]["7d"]
    assert window["n"] >= sensor.FORECAST_RELIABILITY_MIN_SAMPLES
    assert window["bias_pct"] is not None


def test_closed_pv_days_record_trend_samples_and_open_day_does_not():
    """AC-3: closed PV days (one per bucket set) reach the trend; today does not."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.ems_runtime import learned

    coord, starts, tz = _trend_coord(with_challenger=False)
    for s in starts:
        learned.teach_pv(coord, SimpleNamespace(start_utc=s), 0.25, tz)
    days = coord.forecast_error_trend.to_dict()["data"]["pv"]["pv_correction"]["days"]
    assert sorted(days) == ["2026-06-01", "2026-06-02"]
    assert "basis" not in coord.forecast_error_trend.to_dict()  # PV stays untagged


def test_pv_without_issued_forecast_records_nothing():
    """The documented precondition: PV needs an issued forecast per quarter."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.ems_runtime import learned

    coord, starts, tz = _trend_coord(with_challenger=False)
    coord._ems_issued_pv = {}
    for s in starts:
        learned.teach_pv(coord, SimpleNamespace(start_utc=s), 0.25, tz)
    assert coord.forecast_error_trend is None


def test_champion_only_days_never_move_the_planning_bias_correction(monkeypatch):
    """AC-5: many closed champion-only days (strong bias) leave planning at 1.0."""
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
        BIAS_INSUFFICIENT,
    )
    from custom_components.alpha_ems_manager.ems_runtime import learned

    tz = ZoneInfo("Europe/Amsterdam")
    days = 12
    coord = SimpleNamespace(
        ems_learned=LearnedState(),
        forecast_error_trend=None,
        runtime_store=None,
        evidence_store=None,
        ems_store=None,
        _ems_issued_champion={},
        _ems_issued_challenger={},
    )
    starts = [
        (datetime(2026, 6, 1, tzinfo=tz) + timedelta(minutes=15 * i)).astimezone(UTC)
        for i in range(96 * days)
    ]
    for s in starts:
        coord._ems_issued_champion[s] = 0.6  # champion far above the 0.25 actuals
    calls = []
    monkeypatch.setattr(learned, "persist_bias_correction", lambda c: calls.append(c))
    monkeypatch.setattr(
        learned, "update_bias_correction", lambda *a, **k: calls.append(a)
    )
    _feed_load(coord, starts, tz)
    days_recorded = _load_days(coord)["load_champion"]["days"]
    assert len(days_recorded) == days - 1  # the trend did fill
    assert calls == []
    assert getattr(coord, "bias_correction", None) is None
    # A real state, restored fresh, is still neutral for planning.
    assert learned.restore_bias_correction(coord).effective(
        "load", date(2026, 6, days)
    ) == (1.0, BIAS_INSUFFICIENT, "below_minimum_evidence")


# --- trend-only split days (flexible loads) ----------------------------------

NAN = math.nan


def split_day(rows, split=True):
    acc = LoadScoreDay(D0, split=split)
    for a, c, h in rows:
        acc.add(a, c, h)
    return acc


def test_split_marker_defaults_off_and_is_written_only_when_true():
    acc = make_day(0, n=3)
    assert acc.split is False
    assert "split" not in acc.to_dict()
    assert LoadScoreDay.from_dict(acc.to_dict()).split is False
    marked = split_day([(1.0, 1.0, NAN)])
    assert marked.to_dict()["split"] is True
    assert LoadScoreDay.from_dict(marked.to_dict()).split is True


def test_non_flex_stored_bytes_are_unchanged():
    import json

    acc = make_day(0, n=2)
    assert list(acc.to_dict()) == ["day", "actual", "champion", "challenger"]
    assert json.loads(json.dumps(acc.to_dict())) == acc.to_dict()


def test_scores_and_daily_input_unchanged_by_the_split_work():
    acc = make_day(0, n=30)
    s_champ, s_chall = acc.scores()
    assert s_champ.n == s_chall.n == 30
    assert acc.to_daily_input().champion_n == 30
    # A NaN challenger row is still dropped from scores() as before.
    acc.add(0.5, 0.6, NAN)
    assert acc.scores()[0].n == 30
    assert acc.to_daily_input().challenger_n == 30


def test_scores_split_scores_each_side_on_its_own_finite_rows():
    acc = split_day([(1.0, 1.5, NAN)] * 5 + [(1.0, 1.5, 0.5)] * 3)
    s_champ, s_chall = acc.scores_split()
    assert (s_champ.n, s_chall.n) == (8, 3)
    assert s_chall.mae_kwh == pytest.approx(0.5)


def test_scores_split_gives_none_for_a_side_without_finite_rows():
    assert split_day([(1.0, 1.5, NAN)]).scores_split()[1] is None
    champ, chall = split_day([(1.0, NAN, 0.5)]).scores_split()
    assert champ is None and chall.n == 1
    assert LoadScoreDay(D0, split=True).scores_split() == (None, None)


def test_scores_split_ignores_the_challenger_of_an_unmarked_day():
    champ, chall = split_day([(1.0, 1.5, 1.5)] * 30, split=False).scores_split()
    assert champ.n == 30 and chall is None


def test_record_trend_split_mixed_day_records_each_side_with_its_own_n():
    from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
        ErrorTrend,
    )

    acc = split_day([(1.0, 1.5, NAN)] * 60 + [(1.0, 1.5, 0.5)] * MIN_SCORED_STEPS)
    trend = ErrorTrend()
    assert lc.record_trend_split(trend, acc) is True
    q = trend.summary(D0 + timedelta(days=1))["quantities"]["load"]
    assert q["load_champion"]["24h"]["n"] == 60 + MIN_SCORED_STEPS
    assert q["load_challenger"]["24h"]["n"] == MIN_SCORED_STEPS


def test_record_trend_split_skips_a_side_below_the_minimum():
    from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
        ErrorTrend,
    )

    acc = split_day([(1.0, 1.5, NAN)] * 60 + [(1.0, 1.5, 0.5)] * (MIN_SCORED_STEPS - 1))
    trend = ErrorTrend()
    assert lc.record_trend_split(trend, acc) is True
    q = trend.summary(D0 + timedelta(days=1))["quantities"]["load"]
    assert "load_challenger" not in q
    short = split_day([(1.0, 1.5, 0.5)] * (MIN_SCORED_STEPS - 1))
    assert lc.record_trend_split(ErrorTrend(), short) is False


def test_old_unmarked_day_records_the_champion_only():
    from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
        ErrorTrend,
    )

    old = LoadScoreDay.from_dict(
        make_day(0, n=40, champ_err=0.2, chall_err=-0.2).to_dict()
    )
    old.challenger = list(old.champion)  # duplicated champion, no marker
    trend = ErrorTrend()
    assert lc.record_trend_split(trend, old) is True
    q = trend.summary(D0 + timedelta(days=1))["quantities"]["load"]
    assert "load_challenger" not in q and q["load_champion"]["24h"]["n"] == 40


def test_nan_and_marker_round_trip_through_json_and_null():
    import json

    acc = split_day([(1.0, 1.5, NAN), (1.0, 1.5, 0.5)])
    back = LoadScoreDay.from_dict(json.loads(json.dumps(acc.to_dict())))
    assert back.split is True and math.isnan(back.challenger[0])
    assert back.challenger[1] == 0.5
    # A JSON writer that turns NaN into null must restore the same day.
    raw = acc.to_dict()
    raw["challenger"] = [None if math.isnan(v) else v for v in raw["challenger"]]
    nulled = LoadScoreDay.from_dict(raw)
    assert math.isnan(nulled.challenger[0]) and nulled.split is True
    assert [s.n for s in nulled.scores_split()] == [2, 1]


def test_legacy_dict_without_mature_key_loads_and_records_no_maturity_split():
    from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
        LOAD_CHAMPION_ID,
        ErrorTrend,
    )

    acc = make_day(0)
    raw = acc.to_dict()
    assert "mature" not in raw
    loaded = LoadScoreDay.from_dict(raw)
    assert loaded.mature == []
    trend = ErrorTrend()
    assert lc.record_champion_trend(trend, loaded)
    assert trend.day_errors("load", LOAD_CHAMPION_ID)
    assert trend.day_errors("load", "load_champion_mature") == []
    assert trend.day_errors("load", "load_champion_immature") == []


def test_mature_mask_round_trips_and_splits_the_champion_score():
    from custom_components.alpha_ems_manager.ems.forecast.error_trend import ErrorTrend

    acc = LoadScoreDay(D0)
    for q in range(96):
        acc.add(1.0, 1.5, 1.5, mature=q >= 40)
    assert LoadScoreDay.from_dict(acc.to_dict()).mature == acc.mature
    trend = ErrorTrend()
    assert lc.record_champion_trend(trend, acc)
    mature = trend.day_errors("load", "load_champion_mature")
    immature = trend.day_errors("load", "load_champion_immature")
    assert mature[0][1] == 56
    assert immature[0][1] == 40


def test_mask_of_the_wrong_length_records_no_split():
    from custom_components.alpha_ems_manager.ems.forecast.error_trend import ErrorTrend

    acc = make_day(0)
    acc.mature = [True] * 5
    trend = ErrorTrend()
    lc.record_maturity_trend(trend, acc)
    assert trend.day_errors("load", "load_champion_mature") == []


def _split_day():
    acc = LoadScoreDay(D0, split=True)
    for _ in range(96):
        acc.add(0.3, 0.5, 0.2)
    return acc


def _mature_day():
    acc = make_day(0)
    acc.mature = [q >= 40 for q in range(96)]
    return acc


def test_record_functions_pass_the_basis_to_every_trend_record():
    """Each of the four record paths tags its days; no basis leaves them untagged."""
    from custom_components.alpha_ems_manager.ems.forecast.error_trend import ErrorTrend

    cases = (
        (lc.record_trend, make_day(0), {"load_champion", "load_challenger"}),
        (lc.record_champion_trend, make_day(0), {"load_champion"}),
        (lc.record_trend_split, _split_day(), {"load_champion", "load_challenger"}),
        (
            lc.record_maturity_trend,
            _mature_day(),
            {"load_champion_mature", "load_champion_immature"},
        ),
    )
    for fn, acc, expected in cases:
        trend = ErrorTrend()
        fn(trend, acc, basis="flex_v2")
        tags = trend.to_dict()["basis"]["load"]
        assert expected <= set(tags), fn.__name__
        assert all(set(t.values()) == {"flex_v2"} for t in tags.values())
        plain = ErrorTrend()
        fn(plain, acc)
        assert plain.to_dict()["data"] and "basis" not in plain.to_dict()
