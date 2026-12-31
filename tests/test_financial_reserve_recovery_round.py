"""The financial hold starts in the refresh where the LP becomes the live source."""

from __future__ import annotations

import time
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from freezegun import freeze_time
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.backup_reserve import (
    FINANCIAL_MAX_WRITES_PER_DAY,
)
from custom_components.alpha_ems_manager.const import CONTROL_MODE_ACTIVE
from custom_components.alpha_ems_manager.ems.optimizer import solve_plan
from custom_components.alpha_ems_manager.ems_plan_view import build_plan_view

from .ems.integration.conftest import requires_solver
from .ems.test_hold_quarter_end_to_end import _PREFER_KEEP, START, _problem
from .test_backup_reserve_writer import FakeHub, _writer


def _rig(
    coordinator: Any,
    *,
    lp_before: bool,
    lp_after: bool,
    outage: bool = False,
    real_writer: Any = None,
):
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
        # The write gate is fail-closed on an unknown hold benefit (#4087): the
        # rig states a known benefit above the minimum so the raise is allowed.
        patch.object(
            coordinator,
            "holding_benefit",
            {"benefit_eur": 5.0},
            create=True,
        ),
        patch.object(coordinator, "_async_run_shadow", shadow),
        patch.object(coordinator, "_async_live_targets", live),
    ]
    if real_writer is None:
        patches += [
            patch.object(coordinator, "_async_run_backup_reserve_step", writer),
            patch.object(
                coordinator, "_bind_backup_reserve_writer", lambda: SimpleNamespace()
            ),
        ]
    else:
        # The real step and the real writer: only the hub is a fake.
        coordinator.config = replace(
            coordinator.config, managed_backup_reserve=True, probe_hub=True
        )
        patches.append(
            patch.object(
                coordinator, "_bind_backup_reserve_writer", lambda: real_writer
            )
        )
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


async def _real_refresh(coordinator: Any, writer: Any, seed: Any = None) -> None:
    patches, _ = _rig(coordinator, lp_before=False, lp_after=True, real_writer=writer)
    for p in patches:
        p.start()
    try:
        with freeze_time(START):
            if seed is not None:
                seed()  # on the frozen clock the writer's interval uses
            await coordinator.async_refresh()
    finally:
        for p in patches:
            p.stop()


@requires_solver
async def test_real_writer_spends_one_write_in_the_flip_refresh(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hub = FakeHub()
    hub.value = 20  # the emergency level is already in place (running system)
    writer = _writer(hub)
    await _real_refresh(setup_integration.runtime_data, writer)
    assert writer.financial_raised_level == 55
    assert len(hub.writes) == 1


@requires_solver
async def test_real_writer_spent_budget_blocks_the_second_call(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hub = FakeHub()
    hub.value = 20  # the emergency level is already in place (running system)
    writer = _writer(hub)

    def seed() -> None:
        # Today's ledger, so the day roll at the first step keeps the spent budget.
        writer._real.day = dt_util.now().date().isoformat()
        writer._real.financial_today = FINANCIAL_MAX_WRITES_PER_DAY

    await _real_refresh(setup_integration.runtime_data, writer, seed)
    assert hub.writes == []
    assert writer.financial_raised_level is None


@requires_solver
async def test_real_writer_write_interval_blocks_the_second_call(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hub = FakeHub()
    hub.value = 20  # the emergency level is already in place (running system)
    writer = _writer(hub)
    # A write that just happened: the minimum interval has not elapsed.

    def seed() -> None:
        writer._real.last_at = time.monotonic()

    await _real_refresh(setup_integration.runtime_data, writer, seed)
    assert hub.writes == []
