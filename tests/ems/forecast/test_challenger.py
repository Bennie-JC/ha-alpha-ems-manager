"""Tests for the challenger gate."""

from __future__ import annotations

import ast
import copy
import math
from datetime import date, timedelta
from pathlib import Path

from custom_components.alpha_ems_manager.ems.forecast import challenger as ch
from custom_components.alpha_ems_manager.ems.forecast.challenger import (
    DailyInput,
    read_gate,
    update,
    with_gate,
)
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState

D0 = date(2026, 1, 1)


def day(i, champ=2.0, chall=1.0, cn=24, chn=24):
    d = D0 + timedelta(days=i)
    return d, DailyInput(d, champ, chall, cn, chn)


def run(inputs, gate=None):
    for d, item in inputs:
        gate = update(gate, item, d)
    return gate


def test_27_not_switched_28_switched():
    g = run([day(i) for i in range(27)])
    assert g["streak"] == 27 and not g["switched"]
    g = update(g, day(27)[1], day(27)[0])
    assert g["streak"] == 28 and g["switched"]


def test_missing_day_keeps_streak():
    g = run([day(i) for i in range(5)])
    paused = update(g, None, day(5)[0])
    assert paused == g
    g = update(paused, day(6)[1], day(6)[0])
    assert g["streak"] == 5 + 1 and g["last_day"] == day(6)[0].isoformat()


def test_not_better_resets_strictly():
    g = run([day(i) for i in range(5)])
    g = update(g, day(5, champ=1.0, chall=1.0)[1], day(5)[0])
    assert g["streak"] == 0


def test_invalid_day_is_pause_not_reset():
    for bad in (
        {"cn": 19},
        {"chn": 19},
        {"chall": math.nan},
        {"champ": math.inf},
    ):
        g = run([day(i) for i in range(5)])
        assert update(g, day(5, **bad)[1], day(5)[0]) == g


def test_mismatching_input_day_is_pause():
    g = run([day(i) for i in range(5)])
    assert update(g, day(4)[1], day(5)[0]) == g


def test_valid_worse_day_after_pause_resets():
    g = run([day(i) for i in range(5)])
    g = update(g, None, day(5)[0])
    g = update(g, day(6, champ=1.0, chall=2.0)[1], day(6)[0])
    assert g["streak"] == 0 and g["last_day"] == day(6)[0].isoformat()


def test_gap_sequences():
    m = ch.MAX_PAUSE_DAYS
    # (days missing between day 4 and the next valid day, expected streak)
    for missing, expected in ((0, 6), (1, 6), (m, 6), (m + 1, 0)):
        g = run([day(i) for i in range(5)])
        nxt = 5 + missing
        g = update(g, day(nxt)[1], day(nxt)[0])
        assert g["streak"] == expected, missing


def test_pause_longer_than_maximum_resets():
    g = run([day(i) for i in range(5)])
    for i in range(5, 5 + ch.MAX_PAUSE_DAYS):
        g = update(g, None, day(i)[0])
        assert g["streak"] == 5
    g = update(g, None, day(5 + ch.MAX_PAUSE_DAYS)[0])
    assert g["streak"] == 0


def test_pause_can_complete_gate_after_outage():
    g = run([day(i) for i in range(27)])
    g = update(g, None, day(27)[0])
    assert not g["switched"]
    g = update(g, day(28)[1], day(28)[0])
    assert g["streak"] == 28 and g["switched"]


def test_stored_gate_loads_unchanged():
    stored = {"streak": 7, "last_day": "2026-01-07", "switched": False, "recent": []}
    assert ch._parse(stored) == stored
    assert update(stored, None, date(2026, 1, 8)) == stored


def test_switched_is_sticky():
    g = run([day(i) for i in range(28)])
    g = update(g, day(28, chall=9.0)[1], day(28)[0])
    assert g["streak"] == 0 and g["switched"]


def test_malformed_prev_is_fresh():
    for bad in (
        "x",
        42,
        {"streak": "a"},
        {"streak": -1, "switched": False},
        {"streak": True, "switched": False},
        {"streak": 3, "switched": False, "last_day": "nope"},
        {"streak": 3, "switched": 1, "last_day": "2026-01-01"},
        {"streak": 3, "switched": False, "last_day": 5},
    ):
        g = update(bad, day(0)[1], day(0)[0])
        assert {k: g[k] for k in ("streak", "last_day", "switched")} == {
            "streak": 1,
            "last_day": "2026-01-01",
            "switched": False,
        }


def test_update_does_not_mutate():
    prev = {"streak": 3, "last_day": "2026-01-01", "switched": False}
    snap = copy.deepcopy(prev)
    out = update(prev, day(1)[1], day(1)[0])
    assert prev == snap and out is not prev and out["streak"] == 4


def test_state_round_trip_keeps_other_extra():
    state = LearnedState.from_dict({"version": 2, "other": {"a": 1}})
    gate = run([day(i) for i in range(3)])
    state2 = with_gate(state, gate)
    assert state.extra == {"other": {"a": 1}}
    again = LearnedState.from_dict(state2.to_dict())
    assert again == state2 and again.extra["other"] == {"a": 1}
    assert read_gate(again) == gate
    assert read_gate(state) == ch.fresh_gate()


def rec(i, champ=2.0, chall=1.0, cb=1.5, hb=None, n=24, record=True):
    d = D0 + timedelta(days=i)
    return d, DailyInput(d, champ, chall, n, n, cb, hb, record)


def test_recent_records_day_values():
    g = update(None, rec(0, cb=1.5, hb=None)[1], D0)
    assert g["recent"] == [
        {
            "day": "2026-01-01",
            "champion_mae_kwh": 2.0,
            "challenger_mae_kwh": 1.0,
            "champion_bias_pct": 1.5,
            "challenger_bias_pct": None,
            "n": 24,
        }
    ]


def test_recent_capped_newest_kept():
    g = run([rec(i) for i in range(40)])
    days = [r["day"] for r in g["recent"]]
    assert len(days) == ch.RECORD_WINDOW_DAYS == 28
    assert days[0] == (D0 + timedelta(days=12)).isoformat()
    assert days[-1] == (D0 + timedelta(days=39)).isoformat()


def test_same_day_replaces_record():
    g = update(None, rec(0, champ=2.0)[1], D0)
    g = update(g, rec(0, champ=3.0)[1], D0)
    assert [r["champion_mae_kwh"] for r in g["recent"]] == [3.0]


def test_split_day_moves_streak_but_adds_no_record():
    a = run([rec(0), rec(1, record=False), rec(2)])
    b = run([rec(0), rec(1), rec(2)])
    assert {k: a[k] for k in ("streak", "last_day", "switched")} == {
        k: b[k] for k in ("streak", "last_day", "switched")
    }
    assert [r["day"] for r in a["recent"]] == ["2026-01-01", "2026-01-03"]
    w = update(run([rec(0)]), rec(1, chall=9.0, record=False)[1], D0 + timedelta(1))
    assert w["streak"] == 0 and len(w["recent"]) == 1


def test_recent_survives_pause_and_gap_reset():
    g = run([rec(0), rec(1)])
    recent = g["recent"]
    assert update(g, None, D0 + timedelta(2))["recent"] == recent
    assert update(g, rec(5)[1], D0 + timedelta(2))["recent"] == recent
    bad = DailyInput(D0 + timedelta(2), 1.0, 0.5, 3, 3)
    assert update(g, bad, D0 + timedelta(2))["recent"] == recent
    reset = update(g, None, D0 + timedelta(10))
    assert reset["streak"] == 0 and reset["recent"] == recent


def test_malformed_recent_is_empty_or_filtered_and_never_raises():
    base = {"streak": 2, "last_day": "2026-01-02", "switched": False}
    good = {
        "day": "2026-01-01",
        "champion_mae_kwh": 1.0,
        "challenger_mae_kwh": 0.5,
        "champion_bias_pct": None,
        "challenger_bias_pct": 2.0,
        "n": 10,
    }
    for bad in (None, "x", 5, {"a": 1}):
        assert ch._parse({**base, "recent": bad})["recent"] == []
    assert "recent" not in base
    assert ch._parse(base)["recent"] == []
    items = [
        good,
        "x",
        {**good, "day": "nope"},
        {**good, "day": 5},
        {**good, "champion_mae_kwh": float("nan")},
        {**good, "challenger_mae_kwh": float("inf")},
        {**good, "challenger_mae_kwh": "1"},
        {**good, "n": True},
        {**good, "n": -1},
        {**good, "n": 1.5},
    ]
    assert ch._parse({**base, "recent": items})["recent"] == [good]


def test_with_gate_keeps_recent_and_other_extra():
    state = LearnedState.from_dict({"version": 2, "other": {"a": 1}})
    gate = run([rec(i) for i in range(3)])
    again = LearnedState.from_dict(with_gate(state, gate).to_dict())
    assert again.extra["other"] == {"a": 1}
    assert read_gate(again)["recent"] == gate["recent"]


def test_no_homeassistant_import():
    tree = ast.parse(Path(ch.__file__).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        assert not any(n.split(".")[0] == "homeassistant" for n in names)
