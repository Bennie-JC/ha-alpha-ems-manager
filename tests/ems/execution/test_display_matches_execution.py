"""The displayed battery power agrees with what execution does for the run (#4191).

Execution's verdict is derived independently of the display layer: from the
published run target (``lp_target_classified``), ``parse_target`` and
``demand_for``. Comparing against an intent built from the same decision would
be true by construction and prove nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.const import EXECUTION_REDUCTION_TARGET_MET
from custom_components.alpha_ems_manager.ems.execution import (
    decision as decision_module,
)
from custom_components.alpha_ems_manager.ems.execution.decision import (
    attach_decisions,
    mark_recovery_rows,
    signed_power_kw,
)
from custom_components.alpha_ems_manager.ems.execution.translate import RowSpec
from custom_components.alpha_ems_manager.ems_runner import lp_target_classified
from custom_components.alpha_ems_manager.execution import (
    demand_for,
    measure_progress,
    parse_target,
)

START = datetime(2030, 1, 10, 4, 0, tzinfo=UTC)
QUARTER = timedelta(minutes=15)


def _row(index: int, kwh: float, action: str = "charge") -> RowSpec:
    start = START + index * QUARTER
    return RowSpec(start, start + QUARTER, action, kwh, kwh, 0.0, 0.0, 0.0)


def _rows(kwhs: list[float], action: str = "charge") -> list[RowSpec]:
    return [_row(i, kwh, action) for i, kwh in enumerate(kwhs)]


def _build(rows: list[RowSpec], floor: float, soc: float):
    """Return the rows with frozen decisions, as the runner builds them."""
    marked = mark_recovery_rows(rows, max(0.0, floor - soc))
    return attach_decisions(marked, floor_kwh=floor, soc_kwh=soc)


def _execution_moves(rows, floor: float, soc: float) -> bool:
    """Would execution move the battery for the published run target?"""
    raw, _klass = lp_target_classified(rows, START, floor, soc)
    if raw is None:
        return False
    target = parse_target(raw)
    assert target is not None
    demand = demand_for(
        target,
        now=target.window_start,
        progress=measure_progress(accumulated_kwh=0.0, soc_delta_kwh=None),
    )
    return demand.reduction != EXECUTION_REDUCTION_TARGET_MET


def _display_moves(rows) -> bool:
    return any(signed_power_kw(r.decision) != 0.0 for r in rows)


def _agrees(kwhs, floor, soc, action="charge") -> bool:
    rows = _build(_rows(kwhs, action), floor, soc)
    return _display_moves(rows) == _execution_moves(rows, floor, soc)


# (id, row energies, floor, soc, execution moves the battery)
CHARGE_SCENARIOS = [
    pytest.param([0.1451], 9.348, 9.2112, False, id="sub_tolerance_recovery"),
    pytest.param([0.1, 0.1], 9.348, 9.2112, False, id="two_rows_04_15_04_30"),
    pytest.param([0.2, 0.2, 0.2], 10.0, 9.4, True, id="three_rows_0_6_kwh"),
    pytest.param([2.0], 12.0, 10.0, True, id="normal_charge_2_kwh"),
]
SUB_TOLERANCE = CHARGE_SCENARIOS[:2]


@pytest.mark.parametrize(("kwhs", "floor", "soc", "moves"), CHARGE_SCENARIOS)
def test_display_is_non_zero_exactly_when_execution_moves(
    kwhs, floor, soc, moves
) -> None:
    rows = _build(_rows(kwhs), floor, soc)
    assert _execution_moves(rows, floor, soc) is moves
    assert _display_moves(rows) is moves
    for row in rows:
        assert (signed_power_kw(row.decision) != 0.0) is moves
        assert (row.decision.reason == "below_minimum_delivery") is (not moves)


def test_a_plain_hold_shows_zero_and_execution_does_not_move() -> None:
    rows = _build(_rows([0.0, 0.0], action="hold"), 1.0, 5.0)
    assert not _display_moves(rows)
    assert not _execution_moves(rows, 1.0, 5.0)


def test_a_discharge_row_shows_a_negative_power() -> None:
    """Execution is out of scope for a discharge: only the sign is asserted."""
    rows = _build(_rows([1.0], action="discharge"), 1.0, 5.0)
    assert signed_power_kw(rows[0].decision) < 0.0


@pytest.mark.parametrize(("kwhs", "floor", "soc", "moves"), SUB_TOLERANCE)
def test_counter_proof_a_zero_tolerance_display_disagrees(
    monkeypatch, kwhs, floor, soc, moves
) -> None:
    """With the display tolerance gone the check fails, so it can fail."""
    assert _agrees(kwhs, floor, soc)
    monkeypatch.setattr(decision_module, "EXECUTION_TARGET_TOLERANCE_KWH", 0.0)
    assert not _agrees(kwhs, floor, soc)
