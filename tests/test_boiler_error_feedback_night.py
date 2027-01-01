"""The boiler plan-error feedback never changes the executed battery plan.

Mode: shadow. With no plan-error samples the correction is zero, so the same
synthetic night problem gives the battery charge, discharge and hold rows (soc)
and the reserve of the code before the change. The expected rows are fixed
values taken from that code (the optimizer is untouched by this feature).
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.forecast.boiler_draw_profile import (
    build_draw_profile,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_investment_plan_unchanged import _night_problem, _wear


@pytest.mark.parametrize("apply", [False, True])
def test_night_plan_identical_with_zero_correction(monkeypatch, apply) -> None:
    monkeypatch.setattr(ems_runner, "BOILER_ERROR_FEEDBACK_APPLY", apply)
    profile = build_draw_profile((), 7.3)
    by_type = {"workday": profile, "weekend": profile}
    coord = SimpleNamespace(boiler_plan_error_store=SimpleNamespace(days={}))
    fed, heat = ems_runner._boiler_error_feedback(coord, by_type, 0.08)
    assert fed == by_type and heat == 0.08  # no samples: nothing moves
    summary = ems_runner.boiler_draw_profile_summary()["error_feedback"]
    assert summary["heat"] == 0.0 and summary["heat_samples"] == 0
    result = build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh))
    assert np.array_equal(result.charge_ac_kwh, [0.0, 1.0, 0.0, 0.0, 0.0, 0.0])
    assert np.array_equal(result.discharge_ac_kwh, [1.0, 0.0, 0.0, 1.0, 1.0, 1.0])
    assert np.array_equal(result.soc_kwh, [4.0, 5.0, 5.0, 4.0, 3.0, 2.0])
    assert tuple(result.emergency_floor_kwh) == (2.0,) * 6
    assert result.physical_floor_kwh == 1.0
