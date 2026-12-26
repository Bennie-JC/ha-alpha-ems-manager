"""Pure weekly legionella rule with a feasible due step (synthetic values)."""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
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


UTC = UTC
RUN0 = datetime(2027, 1, 5, 2, 0, tzinfo=UTC)


def _run(tracker, start, hours, peak=62.0, power=2000.0, step_min=15, start_c=50.0):
    """Feed a synthetic heat-up: ramp to > 60, hold, then cool below 60."""
    closed = []
    t = start - timedelta(minutes=step_min)
    closed.append(tracker.observe(t, start_c, power))
    steps = int(hours * 60 / step_min) + 1
    for k in range(steps):
        temp = peak if k == steps // 2 else 60.5
        closed.append(
            tracker.observe(start + timedelta(minutes=step_min * k), temp, power)
        )
    end = start + timedelta(minutes=step_min * steps)
    closed.append(tracker.observe(end, 55.0, 0.0))
    closed.append(tracker.observe(end + timedelta(minutes=15), 55.0, 0.0))
    return any(closed), start + timedelta(minutes=step_min * (steps - 1))


def test_real_run_gives_one_cycle_with_peak_and_window():
    tracker = bl.LegionellaTracker()
    recognised, end = _run(tracker, RUN0, 4.0, peak=62.0)
    assert recognised
    assert tracker.last_cycle == RUN0
    assert tracker.peak_c == 62.0
    assert tracker.next_due == RUN0 + timedelta(days=7)
    assert tracker.windows == [
        {"start": RUN0.isoformat(), "end": end.isoformat(), "peak_c": 62.0}
    ]


@pytest.mark.parametrize(
    ("hours", "peak", "power"),
    [
        (0.33, 62.0, 2000.0),  # 20 min above 60 C
        (4.0, 60.5, 2000.0),  # peak below 61
        (4.0, 62.0, None),  # no power reading at all
        (4.0, 62.0, 0.0),  # power never above zero
    ],
)
def test_non_cycles_are_not_recognised(hours, peak, power):
    tracker = bl.LegionellaTracker()
    recognised, _ = _run(tracker, RUN0, hours, peak=peak, power=power)
    assert not recognised
    assert tracker.last_cycle is None
    assert tracker.windows == []


def test_45_minutes_above_60_counts_with_peak_and_power():
    tracker = bl.LegionellaTracker()
    recognised, _ = _run(tracker, RUN0, 0.75)
    assert recognised
    assert tracker.last_cycle == RUN0


def test_exactly_thirty_minutes_counts_and_plateau_at_60_does_not():
    tracker = bl.LegionellaTracker()
    assert _run(tracker, RUN0, 0.5)[0]
    flat = bl.LegionellaTracker()
    t = RUN0
    for _ in range(40):
        flat.observe(t, 60.0, 2000.0)
        t += timedelta(minutes=15)
    flat.observe(t, 50.0, 0.0)
    assert flat.last_cycle is None


def _feed(tracker, start, temps, step_min=5, power=2000.0):
    out = []
    for k, temp in enumerate(temps):
        out.append(
            tracker.observe(start + timedelta(minutes=step_min * k), temp, power)
        )
    return out


def test_one_reading_at_60_inside_a_run_does_not_close_it():
    tracker = bl.LegionellaTracker()
    temps = [61.5] * 7 + [60.0] + [61.0] * 3 + [55.0] * 4
    closed = _feed(tracker, RUN0, temps)
    assert closed.index(True) == 14  # closes only after the grace, not at index 7
    assert sum(closed) == 1
    assert tracker.last_cycle == RUN0
    # time below 60 is not counted: 6 + 3 intervals of 5 min above
    assert tracker.windows[0]["end"] == (RUN0 + timedelta(minutes=50)).isoformat()


def test_reading_at_or_below_60_longer_than_the_grace_closes_the_run():
    tracker = bl.LegionellaTracker()
    closed = _feed(tracker, RUN0, [62.0] * 8 + [59.0] * 4)
    assert closed == [False] * 11 + [True]  # 59 from +40 to +55: 15 min > grace
    assert tracker.last_cycle == RUN0
    again = bl.LegionellaTracker()
    closed = _feed(again, RUN0, [62.0] * 8 + [59.0] * 3)
    assert not any(closed)  # 59 from +40 to +50: exactly the grace, still open


def test_gap_over_30_minutes_closes_the_run_unfinished():
    tracker = bl.LegionellaTracker()
    for k in range(10):
        tracker.observe(RUN0 + timedelta(minutes=15 * k), 62.0, 2000.0)
    later = RUN0 + timedelta(hours=8)
    for k in range(10):
        tracker.observe(later + timedelta(minutes=15 * k), 62.0, 2000.0)
    tracker.observe(later + timedelta(hours=3), 50.0, 0.0)
    assert tracker.last_cycle is None


def test_windows_are_capped_at_26_oldest_dropped():
    tracker = bl.LegionellaTracker()
    for n in range(30):
        _run(tracker, RUN0 + timedelta(days=7 * n), 4.0)
    assert len(tracker.windows) == bl.LEGIONELLA_MAX_WINDOWS == 26
    assert tracker.windows[0]["start"] == (RUN0 + timedelta(days=7 * 4)).isoformat()
    assert tracker.last_cycle == RUN0 + timedelta(days=7 * 29)


@pytest.mark.parametrize(
    "raw", [None, "x", 5, {"windows": "x"}, {"windows": [1]}, {"last_cycle": "bad"}]
)
def test_from_dict_garbage_gives_empty_tracker(raw):
    tracker = bl.LegionellaTracker.from_dict(raw)
    assert tracker.last_cycle is None
    assert tracker.windows == []


# --- element efficiency (issue 3866) ---

ELEMENT_PARAMS = {**PARAMS, "power_max_kw": 2.0}


def _element_load(k, element_steps):
    return BoilerBufferLoad(
        steps=N,
        step_hours=0.25,
        power_max_kw=2.0,
        volume_l=200.0,
        t_min_c=40.0,
        t_max_c=65.0,
        start_temp_c=47.0,
        loss_per_step=0.002,
        t_amb_c=(15.0,) * N,
        draw_kwh_th=(0.0,) * N,
        legionella_by_step=k,
        element_steps=element_steps,
    )


def test_element_steps_reach_in_seven_quarters_not_the_cop_count():
    kw = {"start_temp_c": 47.0, "target_c": 60.0, **ELEMENT_PARAMS}
    assert bl.earliest_reachable_step(element_steps=range(N), **kw) == 7
    assert bl.earliest_reachable_step(**kw) == 2


def test_mixed_mask_uses_cop_before_and_element_after():
    kw = {"start_temp_c": 47.0, "target_c": 60.0, **ELEMENT_PARAMS}
    mixed = bl.earliest_reachable_step(element_steps=range(1, N), **kw)
    assert mixed == 4


@pytest.mark.parametrize("k", [1, 2, 3, 4, 5, 6])
def test_is_reachable_false_before_seven_quarters(k):
    with pytest.raises(ValueError, match="not reachable"):
        _element_load(k, range(N))


@pytest.mark.parametrize("k", [7, 8, 20])
def test_is_reachable_true_from_seven_quarters(k):
    assert _element_load(k, range(N)).is_reachable()


def test_helper_agrees_with_buffer_reachability():
    for mask in (frozenset(), frozenset(range(N)), frozenset(range(10, N))):
        kw = {"start_temp_c": 47.0, "target_c": 60.0, **ELEMENT_PARAMS}
        k = bl.earliest_reachable_step(element_steps=mask, **kw)
        assert k is not None
        assert _element_load(k, mask).is_reachable()
        if k > 1:
            with pytest.raises(ValueError, match="not reachable"):
                _element_load(k - 1, mask)
