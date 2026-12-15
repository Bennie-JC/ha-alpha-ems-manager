"""Pure weekly legionella rule with a feasible due step (synthetic values)."""

from __future__ import annotations

import ast
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.assets import boiler_legionella as bl
from custom_components.alpha_ems_manager.ems.assets.boiler_buffer import (
    BoilerBufferLoad,
)

N = 96
NOW = datetime(2026, 1, 10, 12, 0)
PARAMS = {
    "step_hours": 0.25,
    "power_max_kw": 1.0,
    "volume_l": 200.0,
    "loss_per_step": 0.002,
    "t_amb_c": (15.0,) * N,
    "draw_kwh_th": (0.0,) * N,
}


def reach(start, target=60.0, max_steps=None):
    return bl.earliest_reachable_step(
        start_temp_c=start, target_c=target, max_steps=max_steps, **PARAMS
    )


def load(start, k):
    return BoilerBufferLoad(
        steps=N,
        step_hours=0.25,
        power_max_kw=1.0,
        volume_l=200.0,
        t_min_c=40.0,
        t_max_c=65.0,
        start_temp_c=start,
        loss_per_step=0.002,
        t_amb_c=(15.0,) * N,
        draw_kwh_th=(0.0,) * N,
        legionella_by_step=k,
    )


@pytest.mark.parametrize("start", [45.0, 50.0, 55.0])
def test_unknown_and_overdue_give_earliest_reachable(start):
    k = reach(start)
    assert k is not None and k > 1
    assert bl.legionella_by_step(None, NOW, 15, k, N) == k
    overdue = NOW - timedelta(days=9)
    assert bl.legionella_by_step(overdue, NOW, 15, k, N) == k


def test_recent_cycle_gives_later_rule_step():
    k = reach(50.0)
    last = NOW - timedelta(days=6, hours=20)  # due in 4 h = 16 steps
    assert k < 16  # reachable before the rule step
    assert bl.legionella_by_step(last, NOW, 15, k, N) == 16


def test_recent_cycle_reachability_wins_when_rule_earlier():
    k = reach(50.0)
    last = NOW - timedelta(days=7) + timedelta(minutes=15)  # rule step 1
    assert bl.legionella_by_step(last, NOW, 15, k, N) == k


def test_start_already_hot_returns_one():
    assert reach(61.0) == 1
    assert bl.legionella_by_step(None, NOW, 15, 1, N) == 1


def test_unreachable_returns_none():
    assert reach(20.0, max_steps=2) is None
    assert bl.legionella_by_step(None, NOW, 15, None, N) is None


def test_due_beyond_horizon_returns_none():
    assert bl.legionella_by_step(NOW, NOW, 15, 3, N) is None


def test_next_cycle_due():
    assert bl.next_cycle_due(None) is None
    assert bl.next_cycle_due(NOW) == NOW + timedelta(days=7)


def test_schedule_has_cycle():
    assert bl.schedule_has_cycle([50, 55, 60.0, 50], 2)
    assert not bl.schedule_has_cycle([50, 55, 59.9, 61], 2)


@pytest.mark.parametrize("start", [45.0, 50.0, 55.0])
def test_returned_step_constructs_load_and_step_one_raises(start):
    k = bl.legionella_by_step(None, NOW, 15, reach(start), N)
    assert load(start, k).legionella_by_step == k
    with pytest.raises(ValueError, match="not reachable"):
        load(start, 1)


def test_module_is_pure():
    src = Path(bl.__file__).read_text()
    roots = {
        (n.module or "").split(".")[0] if isinstance(n, ast.ImportFrom) else a.name
        for n in ast.walk(ast.parse(src))
        if isinstance(n, (ast.Import, ast.ImportFrom))
        for a in (getattr(n, "names", None) or [None])
    }
    assert not {"homeassistant", "numpy", "scipy"} & roots


def test_tracker_observes_only_real_hot_readings():
    tracker = bl.LegionellaTracker()
    now = datetime(2027, 1, 5, 12, 0)
    assert tracker.last_cycle is None
    tracker.observe(now, None)
    tracker.observe(now, 59.9)
    assert tracker.last_cycle is None
    tracker.observe(now, 60.0)
    assert tracker.last_cycle == now
    tracker.observe(now + timedelta(hours=1), 50.0)
    assert tracker.last_cycle == now
