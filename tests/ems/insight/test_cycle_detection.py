"""Charge-cycle detection from the measured battery flow (pure)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.insight.cycle_detection import (
    CycleState,
    carry_from_dict,
    carry_to_dict,
    feed,
)

T0 = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)


def _run(samples, state=None, t0=T0):
    """Feed ``(minutes, power_w)`` samples; return the state and every cycle."""
    state = state or CycleState()
    cycles = []
    for minutes, power in samples:
        state, closed = feed(state, t0 + timedelta(minutes=minutes), power)
        cycles.extend(closed)
    return state, cycles


def _seg(first: int, last: int, power: float, step: int = 5):
    """Samples every ``step`` minutes from ``first`` to ``last`` (inclusive)."""
    return [(m, power) for m in range(first, last + 1, step)]


def test_charge_then_discharge_is_one_cycle_with_kwh() -> None:
    # 1 h at +2 kW, 30 min idle, 1 h at -1 kW, then charging again closes it.
    samples = [
        *_seg(0, 55, 2000),
        *_seg(60, 85, 0),
        *_seg(90, 145, -1000),
        *_seg(150, 150, 0),
        (151, 2000),
    ]
    state, cycles = _run(samples)
    assert len(cycles) == 1
    cycle = cycles[0]
    assert cycle.charged_kwh == pytest.approx(2.0, abs=0.01)
    assert cycle.discharged_kwh == pytest.approx(1.0, abs=0.01)
    assert cycle.hold_hours == pytest.approx(0.5, abs=0.01)
    assert cycle.start == T0.isoformat()
    assert state.phase == "charge"  # the next cycle has started


def test_long_idle_after_discharge_closes_the_cycle() -> None:
    samples = [
        *_seg(0, 25, 2000),
        *_seg(30, 35, 0),
        *_seg(40, 65, -2000),
        *_seg(70, 120, 0),
    ]
    state, cycles = _run(samples)
    assert len(cycles) == 1
    assert state.phase is None


def test_partial_cycle_at_the_day_boundary_is_carried_over() -> None:
    before = [*_seg(0, 55, 2000), *_seg(60, 65, 0), *_seg(70, 90, -2000)]
    state, cycles = _run(before)
    assert cycles == []
    carry = carry_to_dict(state)
    assert carry is not None and carry["phase"] == "discharge"
    # A restart (or the new day) resumes from the stored carry.
    resumed = carry_from_dict(carry)
    resumed, cycles = _run(
        [*_seg(95, 120, -2000), *_seg(125, 190, 0)],
        CycleState(**{**resumed.__dict__, "last_ts": None, "last_power_w": None}),
    )
    assert len(cycles) == 1
    assert cycles[0].start == T0.isoformat()
    assert cycles[0].charged_kwh == pytest.approx(2.0, abs=0.01)
    assert cycles[0].discharged_kwh > 0.5


def test_discharge_without_seen_charge_has_unknown_charged_kwh() -> None:
    _, cycles = _run([*_seg(0, 25, -2000), *_seg(30, 100, 0)])
    assert len(cycles) == 1
    assert cycles[0].charged_kwh is None
    assert cycles[0].discharged_kwh == pytest.approx(1.0, abs=0.01)


def test_gap_beyond_limit_invents_no_energy() -> None:
    # A 3 h hole between two charging samples is not integrated.
    state, _ = _run([(0, 2000), (180, 2000)])
    assert state.charged_kwh == pytest.approx(0.0, abs=1e-9)


def test_noise_and_bad_samples_make_no_cycle() -> None:
    _, cycles = _run([(0, 5), (10, None), (20, float("nan")), (30, -10), (90, 0)])
    assert cycles == []


def test_carry_from_garbage_is_empty() -> None:
    assert carry_from_dict("x") == CycleState()
    assert carry_from_dict({"phase": "discharge", "start": "nope"}) == CycleState()
    assert carry_to_dict(CycleState()) is None
