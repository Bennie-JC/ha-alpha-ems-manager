"""The remaining-window value (``valuable_windows``) is display only.

Night fixture comparison: the battery rows and the reserve level are the same
with and without ``note_hold_skip`` / ``snapshot`` bookkeeping.
"""

from __future__ import annotations

import numpy as np

from custom_components.alpha_ems_manager.backup_reserve import BackupReserveWriter
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_investment_plan_unchanged import _night_problem, _wear


def test_night_rows_and_reserve_unchanged_by_valuable_hold_bookkeeping() -> None:
    problem = _night_problem(_wear({}).eur_per_dc_kwh)
    before = build_and_solve(problem)
    writer = BackupReserveWriter()
    state = (
        writer.intended_write_pct,
        writer.last_decision_reason,
        writer.pending_pct,
        list(writer._real.write_log),
    )
    now = "2026-12-31T12:45:00+00:00"
    writer.note_hold_skip(
        "hold_budget_spent",
        "2026-12-31T14:45:00+00:00",
        "2026-12-31",
        0.62,
        now_iso="2026-12-31T11:45:00+00:00",
    )
    snap = writer.snapshot(now_iso=now)
    assert snap["unprotected_valuable_hold"]["valuable_windows"] == 1
    # A refused window without a plan benefit is bookkeeping only as well.
    writer.note_hold_skip(
        "hold_last_slot_reserved",
        "2026-12-31T16:45:00+00:00",
        "2026-12-31",
        None,
        now_iso="2026-12-31T12:50:00+00:00",
    )
    two = writer.snapshot(now_iso=now)
    assert two["unprotected_valuable_hold"]["valuable_windows"] == 1
    assert (
        two["financial_write_summary"]["unprotected_holds"][-1]["estimated_loss_reason"]
        == "benefit_unknown"
    )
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
