"""Mode: shadow. The expected airco sensors never touch the plan (#5001).

Evaluating them leaves the solved night plan, the SoC rows and the reserve
floors exactly as they were.
"""

from __future__ import annotations

import numpy as np
import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from tests.test_airco_expectation import (
    SYNTHETIC_ROLES,
    TODAY,
    TOMORROW,
    WEATHER,
    _coordinator,
    _pin_clock,  # noqa: F401  (autouse fixture: fixed clock)
    _plan_view,
    _records,
    _stub_addback,
    _with_heating,
)
from tests.test_investment_plan_unchanged import _night_problem, _wear


@pytest.mark.parametrize("with_plan", [False, True])
def test_night_plan_identical_before_and_after_the_sensors_run(with_plan) -> None:
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    view = _plan_view(today=1.0, tomorrow=2.0) if with_plan else None
    c = _coordinator(_records(20), options={"device_roles": SYNTHETIC_ROLES}, view=view)
    for description in sensor_module.EXPECTATION_AIRCO_SENSORS:
        description.value_fn(c)
        description.attributes_fn(c)
    after = build_and_solve(_night_problem(wear))
    assert float(before.charge_ac_kwh.sum()) > 0.0  # the fixture really charges
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh


def test_the_sensors_really_report_a_value_in_the_compared_run(monkeypatch) -> None:
    """Counter-proof: the evaluated sensors do produce numbers."""
    c = _coordinator(_records(20))
    assert TODAY.value_fn(c) is not None
    assert TOMORROW.value_fn(c) is not None


def test_value_unchanged_by_the_temperature_status(monkeypatch) -> None:
    """The status fields are read only: the value equals the flat mean."""
    c = _coordinator(_records(20), options={"device_roles": SYNTHETIC_ROLES})
    c.ems_learned = type(
        "L", (), {"thermal": {"heating": {"status": "too_few_days"}}}
    )()
    assert TODAY.value_fn(c) == pytest.approx(47 * 0.1)
    assert TOMORROW.value_fn(c) == pytest.approx(96 * 0.1)
    assert TODAY.attributes_fn(c)["temperature_correction"] == "off"


def test_too_few_days_night_plan_identical_and_display_only(monkeypatch) -> None:
    """Heating fit with too few days: only the display attribute differs."""
    _stub_addback(monkeypatch, (0.0, {}, {}))
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    c = _with_heating(
        _coordinator(_records(20), options=WEATHER),
        {"status": "too_few_days", "days": 13},
    )
    attrs = TODAY.attributes_fn(c)
    for description in sensor_module.EXPECTATION_AIRCO_SENSORS:
        description.value_fn(c)
        description.attributes_fn(c)
    after = build_and_solve(_night_problem(wear))
    assert attrs["temperature_correction_reason"] == "heating_fit_too_few_days"
    assert attrs["display_reason"] == "heating_fit_too_few_days"
    assert attrs["reason"] == "no_temperature_forecast"
    assert attrs["source"] == "history"
    assert TODAY.value_fn(c) == pytest.approx(47 * 0.1)
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
