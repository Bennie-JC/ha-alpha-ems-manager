"""PV evidence block: the adaptive_correction text and the unchanged keys.

Mode: shadow (text only). The night-fixture test proves the battery plan is
unchanged by building the block.
"""

from __future__ import annotations

from datetime import date

import numpy as np

from custom_components.alpha_ems_manager.diagnostics import _pv_evidence_report
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_investment_plan_unchanged import _night_problem


class _History:
    def latest_pv_snapshot(self, day):
        return None

    def pv_outcome(self, day):
        return None

    def pv_snapshots(self, day):
        return [1] if day == date(2026, 12, 29) else []


def test_adaptive_correction_text_names_live_correction() -> None:
    text = _pv_evidence_report(_History(), date(2026, 12, 29))["adaptive_correction"]
    assert isinstance(text, str)
    assert not text.lower().startswith("none")
    assert "Phase 5 recorder" in text
    assert "learned" in text and "live" in text


def test_other_keys_unchanged() -> None:
    block = _pv_evidence_report(_History(), date(2026, 12, 29))
    assert set(block) == {
        "target_day",
        "snapshots_today",
        "snapshots_yesterday",
        "issued_total_kwh",
        "comparison",
        "adaptive_correction",
    }
    assert block["target_day"] == "2026-12-28"
    assert block["snapshots_today"] == 1
    assert block["snapshots_yesterday"] == 0
    assert block["issued_total_kwh"] is None


def test_night_plan_equal_with_pv_evidence_block() -> None:
    before = build_and_solve(_night_problem(0.05))
    _pv_evidence_report(_History(), date(2026, 12, 29))
    after = build_and_solve(_night_problem(0.05))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
