"""Option ``grid_margin_single_count`` through the real call sites (#5349)."""

from __future__ import annotations

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import ems_bridge, ems_runner
from custom_components.alpha_ems_manager.const import (
    CONF_GRID_MARGIN_SINGLE_COUNT,
    DEFAULT_GRID_MARGIN_SINGLE_COUNT,
    DOMAIN,
)
from custom_components.alpha_ems_manager.coordinator import SourceConfig

from .test_ems_shadow_comparisons import _lp_solver
from .test_ems_shadow_runner import NOW, _coordinator, _view


def _entry(options: dict) -> MockConfigEntry:
    return MockConfigEntry(domain=DOMAIN, data={}, options=options)


def test_default_is_off_and_absent_key_equals_default() -> None:
    assert DEFAULT_GRID_MARGIN_SINGLE_COUNT is False
    assert SourceConfig.from_entry(_entry({})).grid_margin_single_count is False
    off = _entry({CONF_GRID_MARGIN_SINGLE_COUNT: False})
    assert SourceConfig.from_entry(off).grid_margin_single_count is False


@pytest.mark.parametrize("flag", [False, True])
def test_option_reaches_the_problem_through_the_runner(flag: bool) -> None:
    cfg = SourceConfig.from_entry(_entry({CONF_GRID_MARGIN_SINGLE_COUNT: flag}))
    assert cfg.grid_margin_single_count is flag
    coord = _coordinator(_lp_solver)
    coord.config.grid_margin_single_count = cfg.grid_margin_single_count
    snap = ems_runner.snapshot_from_refresh(coord, NOW, _view())
    assert snap.grid_margin_single_count is flag
    problem = ems_runner.build_problem_inputs(snap).inputs.problem
    assert problem.grid_margin_single_count is flag
    # the bridge's coordinator reader agrees
    assert (
        ems_bridge.snapshot_from_coordinator(coord, NOW).grid_margin_single_count
        is flag
    )
