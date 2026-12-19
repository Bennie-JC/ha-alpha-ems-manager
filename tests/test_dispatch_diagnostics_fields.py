"""Per-dispatch diagnostics (issue #3078): mode, eps_safe and the dead-man applied.

Synthetic only. D-0387: no dispatch mode is proven emergency-power-safe, so
``eps_safe`` is False everywhere; ``deadman_s`` is the read-back duration and
``None`` without one, never an invented value. Each publish site has its own test.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_MODE_MAP,
    EPS_SAFE_SOURCE_UNPROVEN,
)
from custom_components.alpha_ems_manager.diagnostics import _execution_block

from .test_beta23_lifecycle_reporting import report_at, stage_b_coordinator
from .test_floor_enforcement_own_mode import NOW

FIELDS = {
    "dispatch_mode",
    "eps_safe",
    "eps_safe_source",
    "deadman_s",
    "deadman_applied",
}
SOURCE = "unproven: docs/ems-ng/ALPHAESS_DISPATCH.md"


def _assert_unproven(block: dict) -> None:
    assert set(block) >= FIELDS
    assert block["eps_safe"] is False
    assert block["eps_safe_source"] == SOURCE


@pytest.mark.parametrize("mode", sorted(DISPATCH_MODE_MAP))
def test_every_mode_is_unproven_emergency_power_safe(mode: int) -> None:
    info = DISPATCH_MODE_MAP[mode]
    assert info.eps_safe is False
    assert info.eps_safe_source == SOURCE == EPS_SAFE_SOURCE_UNPROVEN


# --- publish site: _build_control_report safety block (deadman_duration_minutes)
async def test_safety_block_carries_the_fields(
    hass: HomeAssistant, setup_integration: MockConfigEntry, freezer
) -> None:
    freezer.move_to(NOW)
    coordinator = await stage_b_coordinator(hass, setup_integration)
    safety = report_at(coordinator, NOW, [])["safety"]
    _assert_unproven(safety)
    assert safety["deadman_s"] is None and safety["deadman_applied"] is None
    coordinator._deadman_fallback_since = NOW
    assert report_at(coordinator, NOW, [])["safety"]["deadman_applied"] is False


# --- publish site: the Off report's write_boundary
async def test_off_report_write_boundary_carries_the_fields(
    hass: HomeAssistant, setup_integration: MockConfigEntry, freezer
) -> None:
    freezer.move_to(NOW)
    coordinator = await stage_b_coordinator(hass, setup_integration)
    boundary = coordinator._off_report(NOW)["write_boundary"]
    _assert_unproven(boundary)
    assert boundary["deadman_s"] is None and boundary["deadman_applied"] is None


# --- publish site: diagnostics.py execution block
def test_diagnostics_execution_block_carries_the_fields() -> None:
    coordinator = SimpleNamespace(
        control_report={"execution": {"available": True}},
        last_stop=None,
        recent_stops=[],
        dispatch_diagnostics=lambda: {
            "dispatch_mode": 2,
            "eps_safe": False,
            "eps_safe_source": SOURCE,
            "deadman_s": 180.0,
            "deadman_applied": True,
        },
    )
    block = _execution_block(coordinator)
    _assert_unproven(block)
    assert block["dispatch_mode"] == 2
    assert block["deadman_s"] == 180.0 and block["deadman_applied"] is True
    assert block["available"] is True
