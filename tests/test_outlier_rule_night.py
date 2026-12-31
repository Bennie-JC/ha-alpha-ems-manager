"""Mode: shadow. The outlier rule never touches the plan or the learned profile (#5128).

Running the rule over a series with an empty day leaves the solved night plan
and the stored shadow input rows exactly as they were.
"""

from __future__ import annotations

import copy
from datetime import date, timedelta

import numpy as np

from custom_components.alpha_ems_manager.ems.forecast.flex_shadow import (
    outlier_rule_summary,
    shadow_day_row,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from tests.test_investment_plan_unchanged import _night_problem, _wear


def test_night_plan_and_inputs_identical_after_the_rule_runs() -> None:
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    rows: list[dict] = []
    for i, actual in enumerate([9.0] * 8 + [0.5, 9.0]):
        alignment = {
            "day": (date(2027, 1, 1) + timedelta(days=i)).isoformat(),
            "lp_load_kwh": 10.0,
            "addback_kwh": 0.0,
            "actual_base_kwh": actual,
        }
        frozen = copy.deepcopy(alignment)
        prior = copy.deepcopy(rows)
        rows.append(shadow_day_row(alignment, [], rows))
        assert alignment == frozen  # inputs not mutated
        assert rows[:-1] == prior
    summary = outlier_rule_summary(rows)
    assert summary["outlier_days"] == 1  # the rule really ran
    after = build_and_solve(_night_problem(wear))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
