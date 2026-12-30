"""Label consistency (#5172): display and diagnostics values only.

Mode: shadow. Part (a) pins the by-design difference of the stored
``quarter_history`` label with the real recorder; part (d) goes through the
real coordinator call site of ``note_hold_skip``; the night comparison shows
that skip bookkeeping changes neither the real solved battery rows nor the
writer's reserve decisions.
"""

from __future__ import annotations

import numpy as np
import pytest

from custom_components.alpha_ems_manager.backup_reserve import BackupReserveWriter
from custom_components.alpha_ems_manager.ems.execution.translate import (
    ACTION_HOLD,
    ACTION_SELF_CONSUME,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_financial_reserve_handover import (
    START,
    _skip_coord,
    requires_solver,
)
from .test_investment_plan_unchanged import _night_problem, _wear
from .test_planned_action_follows_model import _record


def test_a_modelled_hold_label_differs_by_design_unless_the_option_is_on(
    monkeypatch,
) -> None:
    """(a) Planned -0.347 kWh next to a hold label: the option names the basis."""
    assert _record(monkeypatch, option=False, modelled=-0.347) == (
        ACTION_HOLD,
        pytest.approx(-0.347),
    )
    assert _record(monkeypatch, option=True, modelled=-0.347) == (
        ACTION_SELF_CONSUME,
        pytest.approx(-0.347),
    )


@requires_solver
@pytest.mark.parametrize(
    ("benefit", "loss", "why"),
    [
        (0.0107, 0.0107, None),
        (0.0, None, "benefit_not_positive"),
        (None, None, "benefit_unknown"),
    ],
)
def test_the_coordinator_skip_never_reports_a_false_zero_loss(
    benefit, loss, why, monkeypatch
) -> None:
    """(d) Through the real ``_financial_reserve_handover`` call site."""
    writer = BackupReserveWriter()  # no stored benefit: only the live one counts
    _, run = _skip_coord(writer, benefit, monkeypatch)
    assert run(START) == {}
    entry = writer.snapshot()["financial_write_summary"]["unprotected_holds"][0]
    assert entry["estimated_loss_eur"] == loss
    assert entry["estimated_loss_eur"] != 0
    assert entry["estimated_loss_reason"] == why


def test_night_rows_and_reserve_unchanged_by_skip_bookkeeping() -> None:
    """Real solve: battery rows are identical, writer decisions untouched."""
    problem = _night_problem(_wear({}).eur_per_dc_kwh)
    before = build_and_solve(problem)
    writer = BackupReserveWriter()
    state = (
        writer.intended_write_pct,
        writer.last_decision_reason,
        writer.pending_pct,
        list(writer._real.write_log),
    )
    for i, benefit in enumerate((0.0107, 0.0, None)):
        writer.note_hold_skip("hold_too_short", f"w{i}", "d0", benefit)
    after = build_and_solve(problem)
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert state == (
        writer.intended_write_pct,
        writer.last_decision_reason,
        writer.pending_pct,
        list(writer._real.write_log),
    )
    assert len(writer.snapshot()["financial_write_summary"]["unprotected_holds"]) == 3
