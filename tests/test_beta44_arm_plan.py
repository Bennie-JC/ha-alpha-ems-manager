"""beta.44: one economic campaign can ask for several physical arms.

The DP prices a campaign as one uninterrupted run and charges one fee for it. Stage B
may arm, stop and re-arm several times inside that same campaign: a ``serve_load`` gap
between two exports, or a PV-only ``hold`` inside a charge, each force a stop and a
fresh marker claim. On the 2026-09-05 horizon that was **eleven arms against two
direction changes** — and no published figure said so.

This file pins the counting. It decides nothing: every figure is derived from targets
already published and a trajectory already final, and the release's hard gate is that
no planner digest moves.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from custom_components.alpha_ems_manager.const import (
    EXECUTION_INTENT_NET_EXPORT,
    QUARTER_NOT_EXECUTABLE_BELOW_CONTROLLABLE,
    QUARTER_NOT_EXECUTABLE_INTENT,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

START = datetime(2026, 9, 5, 20, 30, tzinfo=UTC)


def _row(offset: int, *, kwh: float = 0.5, refusal: str | None = None) -> dict:
    start = START + timedelta(minutes=15 * offset)
    return {
        "start": start.isoformat(),
        "end": (start + timedelta(minutes=15)).isoformat(),
        "battery_kwh": kwh,
        "grid_export_target_kwh": kwh,
        "not_executable": refusal,
    }


def _target(
    plan_id: str,
    rows: list[dict],
    *,
    intent: str = EXECUTION_INTENT_NET_EXPORT,
    campaign: str = "c1",
) -> dict:
    return {
        "plan_id": plan_id,
        "campaign_id": campaign,
        "intent": intent,
        "purpose": "export" if intent == EXECUTION_INTENT_NET_EXPORT else "charge",
        "quarter_schedule": rows,
    }


def _run(start_index: int, count: int) -> SimpleNamespace:
    return SimpleNamespace(start_index=start_index, end_index=start_index + count - 1)


def _interval(index: int, marginal: float) -> SimpleNamespace:
    return SimpleNamespace(index=index, marginal_cost_eur=marginal)


def _outcome(intervals, *, campaigns=(), runs=(), direction_changes=0):
    desired = SimpleNamespace(
        intervals=intervals,
        campaigns=campaigns,
        runs=runs,
        direction_changes=direction_changes,
    )
    return SimpleNamespace(desired=desired)


def _holder() -> AlphaEmsCoordinator:
    """Return a coordinator whose ``__init__`` never ran.

    These helpers read their arguments and nothing else -- no hass, no store, no
    config -- so binding them to a bare instance exercises the real methods without
    standing up an integration. A stub with the same shape would be a double that
    drifts.
    """
    return object.__new__(AlphaEmsCoordinator)


def _plan(targets, runs_by_plan, outcome):
    return _holder()._arm_plan_block(outcome, targets, runs_by_plan)


def _stretches(rows: list[dict]) -> list[tuple[int, int]]:
    return _holder()._armable_stretches({"quarter_schedule": rows})


# ===========================================================================
# 1. the arm boundary
# ===========================================================================


def test_a_continuation_of_executable_rows_is_one_arm() -> None:
    """An ordinary quarter boundary claims no marker and mints no run id.

    The slot advances, the sustain path re-arms the dead-man, and the dispatch never
    stops. Counting these would make ``arm_count`` a row count.
    """
    assert _stretches([_row(0), _row(1), _row(2)]) == [(0, 2)]


def test_a_non_executable_gap_creates_a_second_arm() -> None:
    """**The anchor.** A gap forces a stop, and the next row claims again.

    ``executing_quarter`` returns ``None`` for a non-executable row, the tick reads
    that as ``stop``, and the row-scope teardown clears the carried run — so the
    next executable row mints a fresh ``run_id`` and runs the full two-stage arm.

    *Mutation: treat a non-executable row as continuation and this collapses to one.*
    """
    rows = [_row(0), _row(1, refusal=QUARTER_NOT_EXECUTABLE_INTENT), _row(2)]
    assert _stretches(rows) == [(0, 0), (2, 2)]


def test_a_leading_and_trailing_gap_do_not_invent_arms() -> None:
    """Only stretches that contain something armable are arms."""
    rows = [
        _row(0, refusal=QUARTER_NOT_EXECUTABLE_INTENT),
        _row(1),
        _row(2, refusal=QUARTER_NOT_EXECUTABLE_BELOW_CONTROLLABLE),
    ]
    assert _stretches(rows) == [(1, 1)]


def test_a_wholly_unarmable_target_has_no_arm() -> None:
    """This is the refused run, and it is counted as refused rather than as an arm."""
    rows = [
        _row(i, refusal=QUARTER_NOT_EXECUTABLE_BELOW_CONTROLLABLE) for i in range(3)
    ]
    assert _stretches(rows) == []


# ===========================================================================
# 2. the plan block
# ===========================================================================
