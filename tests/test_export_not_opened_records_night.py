"""Export not-opened records (#4916): record only.

Mode: shadow. Filing ``not_opened`` / ``intent_changed`` only writes the
``export_refusals`` dict; the same synthetic night problem gives the same battery
rows and reserve before and after.
"""

from __future__ import annotations

from datetime import timedelta

import numpy as np

from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_export_refusal_records import (
    _no_row_coordinator,
)
from .test_investment_plan_unchanged import _night_problem, _wear


def _plan():
    return build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh))


def test_night_plan_identical_with_not_opened_records_filed() -> None:
    before = _plan()
    coordinator, now = _no_row_coordinator()
    coordinator._note_planned_export_without_row(now)
    changed, now2 = _no_row_coordinator(intent="hold", quarter_intent="hold")
    changed._note_planned_export_without_row(now2 + timedelta(minutes=1))
    after = _plan()
    assert len(coordinator._export_refusals) == 1
    assert len(changed._export_refusals) == 1
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
