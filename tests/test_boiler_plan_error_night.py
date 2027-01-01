"""The boiler plan-error recorder never changes the executed plan.

Mode: shadow. The same synthetic night problem gives the same battery charge,
discharge and hold rows (soc) and the same reserve with the recorder present
(fed through the real settlement point) as without it.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import numpy as np
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.coordinator import _boiler_day_settlement
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_investment_plan_unchanged import _night_problem, _wear


def test_night_plan_identical_with_the_recorder_present(
    setup_integration: MockConfigEntry,
) -> None:
    coordinator = setup_integration.runtime_data
    wear = _wear({}).eur_per_dc_kwh
    absent = build_and_solve(_night_problem(wear))
    assert coordinator.boiler_plan_error_store is not None
    day = date(2026, 12, 28)
    record = SimpleNamespace(
        interval_count=96,
        role_kwh={"boiler": [0.5] * 96},
        boiler_planned_kwh=[0.25] * 96,
        boiler_components=None,
        boiler_temp_c=[48.0] * 96,
    )
    probe = SimpleNamespace(
        boiler_plan_error_store=coordinator.boiler_plan_error_store,
        _prices_for_day=lambda d, n: ([0.2] * n, None),
    )
    assert _boiler_day_settlement(probe, record, day)["coverage"] == 1.0
    assert coordinator.boiler_plan_error_store.days  # the recorder really ran
    present = build_and_solve(_night_problem(wear))
    assert float(absent.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(absent.charge_ac_kwh, present.charge_ac_kwh)
    assert np.array_equal(absent.discharge_ac_kwh, present.discharge_ac_kwh)
    assert np.array_equal(absent.soc_kwh, present.soc_kwh)
    assert absent.emergency_floor_kwh == present.emergency_floor_kwh
    assert absent.physical_floor_kwh == present.physical_floor_kwh
