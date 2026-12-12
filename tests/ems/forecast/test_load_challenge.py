"""Tests for the daily load-forecast scorer feeding the challenger gate."""

from __future__ import annotations

import ast
import math
from datetime import date, timedelta
from pathlib import Path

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


def test_too_few_quarters_leave_streak_at_zero_and_unswitched():
    state = advance_gate(LearnedState(), make_day(0, n=MIN_SCORED_STEPS - 1))
    assert read_gate(state)["streak"] == 0


def test_nan_quarters_are_excluded_from_both_scores():
    acc = make_day(0, n=MIN_SCORED_STEPS)
    acc.add(math.nan, 1.0, 1.0)
    acc.add(1.0, math.nan, 1.0)
    di = acc.to_daily_input()
    assert di.champion_n == di.challenger_n == MIN_SCORED_STEPS


def test_causality_later_actuals_do_not_change_earlier_day():
    a, b = make_day(0), make_day(0)
    nxt = make_day(1)
    nxt2 = make_day(1)
    nxt2.actual = [v * 5 for v in nxt2.actual]
    assert a.to_daily_input() == b.to_daily_input()
    s1 = advance_gate(LearnedState(), a)
    advance_gate(s1, nxt)
    advance_gate(s1, nxt2)
    assert read_gate(s1)["streak"] == 1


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
