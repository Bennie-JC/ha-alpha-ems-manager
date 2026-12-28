"""Option ``execution_safe_start_order`` is plumbing only: the plan is unchanged."""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from custom_components.alpha_ems_manager.const import CONF_EXECUTION_SAFE_START_ORDER
from custom_components.alpha_ems_manager.coordinator import SourceConfig
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_investment_plan_unchanged import _night_problem, _wear


class _Entry:
    def __init__(self, options=None):
        self.data: dict = {}
        self.options = options or {}


def _plan(options: dict):
    return build_and_solve(_night_problem(_wear(options).eur_per_dc_kwh))


@pytest.mark.parametrize("value", [False, True])
def test_night_plan_identical_with_the_option_default_false_and_true(value) -> None:
    """Same battery charge/discharge/hold rows and reserve as the default config."""
    default = _plan({})
    other = _plan({CONF_EXECUTION_SAFE_START_ORDER: value})
    assert float(default.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(default.charge_ac_kwh, other.charge_ac_kwh)
    assert np.array_equal(default.discharge_ac_kwh, other.discharge_ac_kwh)
    assert np.array_equal(default.soc_kwh, other.soc_kwh)
    assert default.emergency_floor_kwh == other.emergency_floor_kwh
    assert default.physical_floor_kwh == other.physical_floor_kwh


def test_source_config_differs_only_in_the_option_field() -> None:
    """No other SourceConfig field depends on the option (no hidden reader)."""
    base = dataclasses.asdict(SourceConfig.from_entry(_Entry()))
    on = dataclasses.asdict(
        SourceConfig.from_entry(_Entry({CONF_EXECUTION_SAFE_START_ORDER: True}))
    )
    assert base.pop("execution_safe_start_order") is False
    assert on.pop("execution_safe_start_order") is True
    assert base == on
