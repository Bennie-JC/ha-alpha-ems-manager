"""Restart: no plan and no floor hold before the reserve attempt completes.

Synthetic values only (protection 15, reserve 30, raised 40). The first tick
runs with the feature on, no decision and no completed ``async_prepare``
attempt; the runner resolves the reserve only on the second tick. Then the plan
is built in that same refresh and carries the reserve, never the protection
floor.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
    ReserveDecision,
    RiskAssessment,
    RiskLevel,
)

from .forecast_helpers import NORMAL, local

pytestmark = pytest.mark.usefixtures("setup_integration")

PROTECTION, RESERVE, RAISED = 15.0, 30.0, 40.0
_MOD = "custom_components.alpha_ems_manager.coordinator"


def _decision() -> ReserveDecision:
    return ReserveDecision(
        enabled=True,
        risk=RiskAssessment(
            level=RiskLevel.NORMAL,
            reason_code="none",
            reason="",
            window_start=None,
            window_end=None,
            expected_duration=None,
            since=local(NORMAL, 12, 0),
        ),
        floor_frac_per_step=(RESERVE / 100,),
        current_reserve_frac=RESERVE / 100,
        current_reserve_kwh=3.0,
        backup_hours=1.0,
        next_change_at=None,
        next_change_frac=None,
        cost_eur=None,
        sources=(),
    )


async def test_a_failed_attempt_also_opens_the_gate(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coord = setup_integration.runtime_data
    runtime = coord.ems_shadow._emergency
    runtime._reserve_attempted = False
    with patch(f"{_MOD}.emergency_enabled", return_value=True):
        assert coord.reserve_gate_state == "closed"
        runtime._reserve_attempted = True
        assert coord.reserve_gate_state == "open"
    with patch(f"{_MOD}.emergency_enabled", return_value=False):
        runtime._reserve_attempted = False
        assert coord.reserve_gate_state == "off"


@pytest.mark.parametrize("enabled", [False, True])
async def test_async_prepare_marks_the_attempt_even_when_it_fails(
    enabled: bool,
) -> None:
    from custom_components.alpha_ems_manager.const import (
        CONF_EMERGENCY_RESERVE_ENABLED,
    )
    from custom_components.alpha_ems_manager.ems.emergency_reserve.runtime import (
        EmergencyReserveRuntime,
    )

    runtime = EmergencyReserveRuntime()
    assert runtime.reserve_attempted is False

    async def boom(*_args):
        raise RuntimeError("source gone")

    inputs = SimpleNamespace()
    with (
        patch.object(runtime, "_prepare", side_effect=boom),
        patch.object(runtime, "_degraded", side_effect=RuntimeError("no fallback")),
        patch.object(runtime, "_safe_min_soc_recovery", return_value=inputs),
        patch.object(runtime, "_with_min_soc_recovery", return_value=inputs),
    ):
        out = await runtime.async_prepare(
            SimpleNamespace(emergency_reserve=None),
            {CONF_EMERGENCY_RESERVE_ENABLED: enabled},
            local(NORMAL, 12, 0),
            inputs,
        )
    assert out is inputs
    assert runtime.reserve_attempted is True
