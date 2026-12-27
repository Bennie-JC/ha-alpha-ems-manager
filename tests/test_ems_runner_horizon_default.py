"""The runner's default plan horizon: 48 h (192 steps), extended stays off."""

from __future__ import annotations

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    CONF_HORIZON_EXTENDED_ENABLED,
    DEFAULT_HORIZON_EXTENDED_ENABLED,
)
from custom_components.alpha_ems_manager.ems_bridge import MAX_STEPS, MAX_STEPS_EXTENDED

from .test_ems_runner_plan_inputs import _coord
from .test_ems_shadow_runner import NOW, _view


def _steps(options):
    coord = _coord()
    coord.entry.options = options
    return ems_runner.snapshot_from_refresh(coord, NOW, _view()).horizon_steps


def test_default_constants_are_48h_and_extended_off():
    assert DEFAULT_HORIZON_EXTENDED_ENABLED is False
    assert MAX_STEPS == 192
    assert MAX_STEPS_EXTENDED == 384


def test_snapshot_without_the_option_has_192_steps():
    assert _steps({}) == 192


def test_snapshot_with_the_option_false_has_192_steps():
    assert _steps({CONF_HORIZON_EXTENDED_ENABLED: False}) == 192


def test_snapshot_with_the_option_true_has_384_steps():
    assert _steps({CONF_HORIZON_EXTENDED_ENABLED: True}) == 384
