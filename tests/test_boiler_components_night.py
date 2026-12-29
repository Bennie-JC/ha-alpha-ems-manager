"""The boiler components on a day record (#4900) never change the executed plan.

Mode: shadow. The same synthetic night problem gives the same battery charge,
discharge and hold rows, the same reserve and the same boiler rows with a
``boiler_components`` map stored on a day record beside it.
"""

from __future__ import annotations

import numpy as np

from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.storage import DayRecord

from .test_investment_plan_unchanged import _night_problem, _wear


def test_night_plan_identical_with_boiler_components_fed() -> None:
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    record = DayRecord(interval_count=96)
    comps = {
        k: 0.5
        for k in (
            "draw",
            "losses",
            "heat_up",
            "legionella_extra",
            "element",
            "heat_pump",
        )
    }
    assert record.note_boiler_plan({40: 0.3}, 0, "t", comps)
    assert record.boiler_components == comps
    after = build_and_solve(_night_problem(wear))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
    assert getattr(before, "load_values", None) is None or all(
        np.array_equal(v, after.load_values[k]) for k, v in before.load_values.items()
    )
