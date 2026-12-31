"""Option ``tolerate_role_gaps`` (default off, unread): field and night plan."""

from __future__ import annotations

import numpy as np
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_TOLERATE_ROLE_GAPS,
    DEFAULT_TOLERATE_ROLE_GAPS,
    DOMAIN,
)
from custom_components.alpha_ems_manager.coordinator import SourceConfig
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .ems.integration.conftest import requires_solver
from .test_investment_plan_unchanged import _night_problem, _wear

pytestmark = requires_solver


def _field(options: dict) -> bool:
    entry = MockConfigEntry(domain=DOMAIN, data={}, options=options)
    return SourceConfig.from_entry(entry).tolerate_role_gaps


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ({}, False),
        ({CONF_TOLERATE_ROLE_GAPS: None}, False),
        ({CONF_TOLERATE_ROLE_GAPS: False}, False),
        ({CONF_TOLERATE_ROLE_GAPS: True}, True),
    ],
)
def test_tolerate_role_gaps_field(options, expected) -> None:
    assert DEFAULT_TOLERATE_ROLE_GAPS is False
    assert _field(options) is expected


def test_night_plan_equal_for_tolerate_role_gaps_absent_false_true() -> None:
    plans = []
    for options in (
        {},
        {CONF_TOLERATE_ROLE_GAPS: False},
        {CONF_TOLERATE_ROLE_GAPS: True},
    ):
        _field(options)  # the option is built into the config; nothing reads it
        plans.append(build_and_solve(_night_problem(_wear(options).eur_per_dc_kwh)))
    base = plans[0]
    assert float(base.charge_ac_kwh.sum()) > 0.0
    for other in plans[1:]:
        assert np.array_equal(base.charge_ac_kwh, other.charge_ac_kwh)
        assert np.array_equal(base.discharge_ac_kwh, other.discharge_ac_kwh)
        assert np.array_equal(base.soc_kwh, other.soc_kwh)
        assert base.emergency_floor_kwh == other.emergency_floor_kwh
