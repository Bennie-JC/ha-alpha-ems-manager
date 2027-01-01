"""The outlook-clamp diagnostics never change the battery plan.

Mode: shadow (diagnostics only, always recorded). The same synthetic night
problem gives the same battery rows and reserve whether or not the clamp
fields are carried into the insight snapshot.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from custom_components.alpha_ems_manager.ems.insight.snapshot import terminal_detail
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems.optimizer.terminal import TerminalValue

from .test_investment_plan_unchanged import _night_problem, _wear

TV = TerminalValue(8.0, (), (0.2,))


def test_clamp_fields_leave_night_plan_unchanged() -> None:
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    problem = replace(_night_problem(wear), terminal=TV)
    end = float(before.soc_kwh[-1])
    detail = terminal_detail(
        problem.terminal, end, 1.0, "conservative_outlook", (0.4, 0.2, 0.3, 0.2, "p25")
    )
    after = build_and_solve(_night_problem(wear))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
    d = dict(snap.plan_terminal_detail)
    assert d["clamp_binding"] == "p25" and d["clamp_eur_kwh"] == 0.2
    assert (
        snap.plan_terminal_detail[:9]
        == terminal_detail(TV, before.end_soc_kwh, 1.0, "conservative_outlook")[:9]
    )
    assert terminal_detail(None, 1.0, 1.0, "none", (1, 2, 3, 4, "p25")) is None
