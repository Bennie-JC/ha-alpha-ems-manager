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
