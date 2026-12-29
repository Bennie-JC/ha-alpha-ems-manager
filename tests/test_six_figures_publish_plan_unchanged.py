"""Publishing the six figures never feeds the battery plan."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from custom_components.alpha_ems_manager.diagnostics import _finance_days_block
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.sensor_provider import (
    six_figures_attributes,
)
from tests.test_diagnostics import _FINANCE_ROWS, _FakeFinanceStore
from tests.test_investment_plan_unchanged import _night_problem


def test_battery_plan_equal_with_the_publishing_code_running() -> None:
    before = build_and_solve(_night_problem(0.05))
    coord = SimpleNamespace(finance_day_store=_FakeFinanceStore(_FINANCE_ROWS))
    assert six_figures_attributes(coord)["six_figures_regime"] is not None
    assert "six_figures" in _finance_days_block(coord)
    after = build_and_solve(_night_problem(0.05))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh


def test_plan_unchanged_after_period_change() -> None:
    """The plan is identical before and after the (local-date) publish."""
    before = build_and_solve(_night_problem(0.05))
    coord = SimpleNamespace(finance_day_store=_FakeFinanceStore(_FINANCE_ROWS))
    six_figures_attributes(coord)
    after = build_and_solve(_night_problem(0.05))
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)


def test_plan_unchanged_multi_regime_publish() -> None:
    """Publishing per-regime figures of a two-regime period leaves the plan alone."""
    before = build_and_solve(_night_problem(0.05))
    coord = SimpleNamespace(finance_day_store=_FakeFinanceStore(_FINANCE_ROWS))
    attrs = six_figures_attributes(coord)
    assert len(attrs["lifetime_regimes"]) >= 2
    after = build_and_solve(_night_problem(0.05))
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
