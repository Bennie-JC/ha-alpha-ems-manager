"""Option ``pv_charge_surplus_only`` through the real call sites (#5478)."""

from __future__ import annotations

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import ems_bridge, ems_runner
from custom_components.alpha_ems_manager.const import (
    CONF_PV_CHARGE_SURPLUS_ONLY,
    DEFAULT_PV_CHARGE_SURPLUS_ONLY,
    DOMAIN,
)
from custom_components.alpha_ems_manager.coordinator import SourceConfig

from .test_ems_shadow_comparisons import _lp_solver
from .test_ems_shadow_runner import NOW, _coordinator, _view


def _entry(options: dict) -> MockConfigEntry:
    return MockConfigEntry(domain=DOMAIN, data={}, options=options)


def test_default_is_off_and_absent_key_equals_default() -> None:
    assert DEFAULT_PV_CHARGE_SURPLUS_ONLY is False
    assert SourceConfig.from_entry(_entry({})).pv_charge_surplus_only is False
    off = _entry({CONF_PV_CHARGE_SURPLUS_ONLY: False})
    assert SourceConfig.from_entry(off).pv_charge_surplus_only is False


@pytest.mark.parametrize("flag", [False, True])
def test_option_reaches_the_problem_through_the_runner(flag: bool) -> None:
    cfg = SourceConfig.from_entry(_entry({CONF_PV_CHARGE_SURPLUS_ONLY: flag}))
    assert cfg.pv_charge_surplus_only is flag
    coord = _coordinator(_lp_solver)
    coord.config.pv_charge_surplus_only = cfg.pv_charge_surplus_only
    snap = ems_runner.snapshot_from_refresh(coord, NOW, _view())
    assert snap.pv_charge_surplus_only is flag
    problem = ems_runner.build_problem_inputs(snap).inputs.problem
    assert problem.pv_charge_surplus_only is flag
    # the bridge's coordinator reader agrees
    assert (
        ems_bridge.snapshot_from_coordinator(coord, NOW).pv_charge_surplus_only is flag
    )
