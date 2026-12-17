"""Restart: no plan and no floor hold before the reserve attempt completes.

Synthetic values only (protection 15, reserve 30, raised 40). The first tick
runs with the feature on, no decision and no completed ``async_prepare``
attempt; the runner resolves the reserve only on the second tick. Then the plan
is built in that same refresh and carries the reserve, never the protection
floor.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.coordinator import _plan_floor_energy_kwh
from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
    ReserveDecision,
    RiskAssessment,
    RiskLevel,
)

from .forecast_helpers import NORMAL, history_before, local, refresh_at, seed
from .test_reserve_published import _plan_for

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


async def test_no_plan_or_command_until_the_reserve_attempt_completes(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coord = setup_integration.runtime_data
    seed(coord, history_before(NORMAL))
    runtime = coord.ems_shadow._emergency
    coord.emergency_reserve = None
    runtime._reserve_attempted = False
    builds: list[float | None] = []

    def build(**_kwargs):
        pct = coord._reserve_percent_now()
        builds.append(pct)
        floor = PROTECTION if pct is None else max(PROTECTION, pct)
        return _plan_for(floor)

    runner_steps = {"resolve": False}

    async def fake_runner(now, view, *_rest):
        if runner_steps["resolve"]:
            coord.emergency_reserve = _decision()
            runtime._reserve_attempted = True
            runtime.reserve_source = "fresh"
        return ()

    sent: list = []

    async def send(steps, *, now, verify):
        sent.append(steps)
        return True

    with (
        patch(f"{_MOD}.emergency_enabled", return_value=True),
        patch.object(coord, "_build_battery_plan", side_effect=build),
        patch.object(coord, "_async_live_targets", side_effect=fake_runner),
        patch.object(coord, "_async_send_locked", side_effect=send),
    ):
        # Phase 1: the attempt has not completed.
        await refresh_at(coord, local(NORMAL, 12, 5))
        assert coord.reserve_gate_state == "closed"
        assert coord.data["battery_plan"] is None
        assert builds == []
        written = await coord._async_write_floor_hold(
            (SimpleNamespace(),), 31, now=local(NORMAL, 12, 5), verify=None
        )
        assert written is False
        assert sent == []
        diag = await async_get_config_entry_diagnostics(hass, setup_integration)
        assert diag["reserve_gate"]["state"] == "closed"
        assert diag["reserve_gate"]["attempted"] is False

        # Phase 2: the runner resolves the reserve during this refresh.
        runner_steps["resolve"] = True
        await refresh_at(coord, local(NORMAL, 12, 20) + timedelta(seconds=1))
        assert coord.reserve_gate_state == "open"
        assert builds == [RESERVE]  # built once, after the attempt
        plan = coord.data["battery_plan"]
        assert plan.reserve.write_floor_percent == RESERVE
        # Projection floor and the command floor carry the reserve.
        limits = plan.state.limits
        assert _plan_floor_energy_kwh(plan, limits) == limits.energy_for_soc(RESERVE)
        assert _plan_floor_energy_kwh(plan, limits) > limits.energy_for_soc(PROTECTION)
        assert coord._plan_floor_percent() == RESERVE + 1  # ceil + 1
        coord._discharge_cutoff_readback = lambda: 10
        assert coord._floor_hold_percent() == RESERVE + 1
        assert (
            await coord._async_write_floor_hold(
                (SimpleNamespace(),), 31, now=local(NORMAL, 12, 20), verify=None
            )
            is True
        )
        assert len(sent) == 1
        diag = await async_get_config_entry_diagnostics(hass, setup_integration)
        assert diag["reserve_gate"]["state"] == "open"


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
