"""Building the six-figure dashboard section never changes the battery plan."""

from __future__ import annotations

import numpy as np

from custom_components.alpha_ems_manager.dashboard import generator as gen
from custom_components.alpha_ems_manager.dashboard import titles
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from tests.test_investment_plan_unchanged import _night_problem


def test_battery_plan_equal_with_the_six_figure_card_built() -> None:
    before = build_and_solve(_night_problem(0.05))
    card = gen._six_figures_card("sensor.x", lambda k: titles.TITLES["en"][k])
    assert card["type"] == "markdown"
    after = build_and_solve(_night_problem(0.05))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
