"""Mode: shadow. The device demand unit fields never touch the plan (#5037).

Diagnostics only: building the report leaves the solved night plan, the SoC
rows and the reserve floors exactly as they were.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from custom_components.alpha_ems_manager import diagnostics as d
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from tests.test_investment_plan_unchanged import _night_problem, _wear


def test_night_plan_identical_before_and_after_the_report_runs() -> None:
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    coordinator = SimpleNamespace(
        ems_learned=LearnedState(
            extra={"device_demand": {"ev": {"kwh_per_day": 8.0, "confidence": 0.9}}}
        ),
        config=SimpleNamespace(boiler_kwh_day_override=4.0, ev_kwh_day_override=None),
    )
    report = d._device_demand_report(coordinator)
    assert report["devices"]["ev"]["unit"] == "kWh/day"
    after = build_and_solve(_night_problem(wear))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh


def test_role_without_learned_value_has_none_and_the_unit() -> None:
    coordinator = SimpleNamespace(
        ems_learned=LearnedState(
            extra={"device_demand": {"ev": {"kwh_per_day": None}}}
        ),
        config=SimpleNamespace(boiler_kwh_day_override=None, ev_kwh_day_override=None),
    )
    entry = d._device_demand_report(coordinator)["devices"]["ev"]
    assert entry["kwh_per_day"] is None and entry["value"] is None
    assert entry["unit"] == "kWh/day"
