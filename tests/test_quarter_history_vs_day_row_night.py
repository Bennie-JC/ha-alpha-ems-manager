"""Night fixture for ``quarter_history_vs_day_row`` (#4875).

Mode: shadow. The block only reads sealed day rows and quarter history; the
same synthetic night problem gives the same battery rows and reserve before
and after the block is built, and the block leaves its inputs unchanged.
"""

from __future__ import annotations

import copy
from types import SimpleNamespace

import numpy as np

from custom_components.alpha_ems_manager import diagnostics as diag
from custom_components.alpha_ems_manager.ems.insight.day_history import (
    FinanceDay,
    encode_row,
)
from custom_components.alpha_ems_manager.ems.insight.evidence_sections import (
    history_entry,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from tests.ems.insight.test_evidence_sections import _trace

from .test_investment_plan_unchanged import _night_problem, _wear

DAY = "2030-01-10"


def _plan():
    return build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh))


def test_night_plan_identical_with_quarter_history_vs_day_row_built() -> None:
    before = _plan()
    quarters = [
        history_entry(_trace(), grid_p1_net_kwh=-0.2),
        history_entry(_trace(measured_grid_kw=0.4)),
    ]
    snapshot = copy.deepcopy(quarters)
    rows = [encode_row(FinanceDay(date=DAY, export_kwh=0.3))]
    coord = SimpleNamespace(
        evidence_store=SimpleNamespace(
            get_day=lambda d: {"quarter_history": {"quarters": quarters}}
        )
    )
    block = diag._quarter_history_vs_day_row_block(coord, {"rows": rows})
    after = _plan()
    assert block["days"][0]["quarters_covered"] == 2
    assert quarters == snapshot
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
