"""The financial hold starts in the refresh where the LP becomes the live source."""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from unittest.mock import patch

import pytest
from freezegun import freeze_time
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import CONTROL_MODE_ACTIVE
from custom_components.alpha_ems_manager.ems.optimizer import solve_plan
from custom_components.alpha_ems_manager.ems_plan_view import build_plan_view

from .ems.integration.conftest import requires_solver
from .ems.test_hold_quarter_end_to_end import _PREFER_KEEP, START, _problem


def _rig(coordinator: Any, *, lp_before: bool, lp_after: bool, outage: bool = False):
    """Patch the coordinator so the source flips during ``_async_run_shadow``."""
    problem = _problem(_PREFER_KEEP, soc0=5.0, load=1.0)
    view = build_plan_view(solve_plan(problem), problem, START)
    state = {"lp": lp_before}
    writer_calls: list[dict[str, Any]] = []

    async def shadow(now: Any, shadow_view: Any) -> None:
        state["lp"] = lp_after

    async def live(now: Any, shadow_view: Any, before: Any = ()) -> Any:
        return coordinator.execution_targets

    async def writer(writer_obj: Any, now: Any, **kwargs: Any) -> None:
        writer_calls.append(kwargs)

    coordinator.control_mode = CONTROL_MODE_ACTIVE
    coordinator.config = replace(coordinator.config, control_execution_enabled=True)
    patches = [
        patch.object(
            coordinator, "lp_plan_view", lambda: view if state["lp"] else None
        ),
        patch.object(coordinator, "_read_soc_percent", lambda: 55.5),
        patch.object(coordinator, "_reserve_percent_now", lambda: 20.0),
        patch.object(coordinator, "_outage_gate_open", lambda: outage),
        patch.object(coordinator, "_async_run_shadow", shadow),
        patch.object(coordinator, "_async_live_targets", live),
        patch.object(coordinator, "_async_run_backup_reserve_step", writer),
        patch.object(coordinator, "_bind_backup_reserve_writer", lambda: object()),
    ]
    return patches, writer_calls


async def _refresh(coordinator: Any, **kw: Any) -> list[dict[str, Any]]:
    patches, calls = _rig(coordinator, **kw)
    for p in patches:
        p.start()
    try:
        with freeze_time(START):
            await coordinator.async_refresh()
    finally:
        for p in patches:
            p.stop()
    return calls


@requires_solver
async def test_source_flip_in_refresh_hands_financial_target_to_writer(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    calls = await _refresh(
        setup_integration.runtime_data, lp_before=False, lp_after=True
    )
    assert len(calls) == 2
    assert "financial_target" not in calls[0]
    assert calls[1]["financial_target"] == 55.0


@requires_solver
@pytest.mark.parametrize("flag", [True, False])
async def test_reserve_step_runs_once_without_a_source_change(
    hass: HomeAssistant, setup_integration: MockConfigEntry, flag: bool
) -> None:
    calls = await _refresh(
        setup_integration.runtime_data, lp_before=flag, lp_after=flag
    )
    assert len(calls) == 1


@requires_solver
async def test_open_outage_gate_gives_no_financial_target_on_second_call(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    calls = await _refresh(
        setup_integration.runtime_data, lp_before=False, lp_after=True, outage=True
    )
    assert all("financial_target" not in c for c in calls)
