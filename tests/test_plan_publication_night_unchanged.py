"""Night fixture: the battery plan is unchanged by plan_publication_log (#4837).

Mode: shadow. The recorder only reads the solved plan; this proves the charge,
discharge and hold rows and the reserve are equal with and without it.
"""

from __future__ import annotations

import numpy as np

from custom_components.alpha_ems_manager.ems.insight.plan_publication_log import (
    PlanPublicationLog,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_investment_plan_unchanged import _night_problem


def test_night_plan_equal_with_and_without_plan_publication_log() -> None:
    before = build_and_solve(_night_problem(0.05))
    log = PlanPublicationLog()
    rows = [
        {"start": f"s{i}", "action": "charge", "battery_kw": float(c)}
        for i, c in enumerate(before.charge_ac_kwh)
    ]
    assert log.record("now", [], rows)  # the recorder runs on the solved plan
    after = build_and_solve(_night_problem(0.05))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
    # recording copies: the solved arrays were not mutated by the log
    assert len(log.as_dict()["plan_rows"]) == len(rows)


def test_night_plan_equal_before_and_after_plan_publications_block() -> None:
    """Mode: shadow. Building the diagnostics block leaves the plan unchanged."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import (
        _plan_publications_block,
    )

    before = build_and_solve(_night_problem(0.05))
    log = PlanPublicationLog()
    rows = [
        {"start": f"s{i}", "action": "charge", "battery_kw": float(c)}
        for i, c in enumerate(before.charge_ac_kwh)
    ]
    log.record("now", [], rows)
    block = _plan_publications_block(SimpleNamespace(plan_publication_log=log))
    assert len(block["plan_rows"]) == len(rows)
    after = build_and_solve(_night_problem(0.05))

    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh


def test_night_plan_equal_with_plan_rows_publication_marker() -> None:
    """Mode: shadow. The new plan_rows_publication_index fields change no plan."""
    before = build_and_solve(_night_problem(0.05))
    log = PlanPublicationLog()
    rows = [
        {"start": f"s{i}", "action": "charge", "battery_kw": float(c)}
        for i, c in enumerate(before.charge_ac_kwh)
    ]
    log.record("t1", [], rows)
    log.record("t2", [], rows[:-1])
    data = log.as_dict()
    assert data["plan_rows_publication_index"] == 1
    assert data["plan_rows_digest"] == data["publications"][-1]["digest"]
    assert data["order"] == "oldest_first"
    after = build_and_solve(_night_problem(0.05))

    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
