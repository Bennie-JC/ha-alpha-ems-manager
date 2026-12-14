"""Reserve-recovery status: pure helper, runner wiring and diagnostics block."""

from __future__ import annotations

import asyncio
import dataclasses

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.emergency_reserve.recovery_status import (
    recovery_status,
)
from custom_components.alpha_ems_manager.ems.optimizer.model import _recovery_open
from tests.ems.test_emergency_reserve_runtime import _off, _recovery_inputs
from tests.ems.test_recovery_unconfirmed_e2e import (
    MIN_KWH,
    RUNNER_NOW,
    SHORTFALL,
    SOC_KWH,
    _coord,
    _view_at,
)
from tests.test_ems_shadow_runner import no_registry_cache  # noqa: F401

KEYS = {
    "active",
    "charge_only",
    "budget_kwh",
    "measured_soc_kwh",
    "floor_kwh",
    "blocked_steps",
}


async def _status(**kw):
    out = await _off(_recovery_inputs(**kw))
    return out.problem, recovery_status(out.problem)


async def test_blocked_quarter_with_budget_is_active_and_charge_only():
    problem, status = await _status()
    assert set(status) == KEYS
    assert status["active"] is True
    assert status["charge_only"] is True
    assert status["budget_kwh"] == pytest.approx(1.0)
    assert status["measured_soc_kwh"] == pytest.approx(1.0)
    assert status["floor_kwh"] == pytest.approx(2.0)
    assert status["blocked_steps"] == problem.steps


@pytest.mark.parametrize("kw", [{"grid": False}, {"path": False}, {"soc": 2.0}])
async def test_no_permission_or_no_shortfall_is_inactive(kw):
    problem, status = await _status(**kw)
    assert status["active"] is False
    assert status["charge_only"] is False
    assert status["budget_kwh"] == 0.0
    assert status["active"] == _recovery_open(problem)


async def test_unblocked_shortfall_is_active_without_a_block():
    _, status = await _status(block=False)
    assert set(status) == KEYS
    assert status["active"] is True
    assert status["blocked_steps"] == 0
    assert status["budget_kwh"] == pytest.approx(1.0)


async def test_active_agrees_with_recovery_open_on_every_variant():
    problem, _ = await _status()
    mask = np.zeros(problem.steps, dtype=bool)
    mask[0] = True
    variants = [
        problem,
        dataclasses.replace(problem, recovery_grid_charge_kwh=0.0),
        dataclasses.replace(problem, block_arbitrage=False),
        dataclasses.replace(
            problem, block_arbitrage=False, block_arbitrage_steps=tuple(mask)
        ),
        dataclasses.replace(problem, allow_grid_charging=False),
        dataclasses.replace(problem, grid_charge_write_path=False),
    ]
    for p in variants:
        status = recovery_status(p)
        assert status["active"] == bool(_recovery_open(p))
    assert recovery_status(variants[3])["blocked_steps"] == 1


@pytest.mark.usefixtures("no_registry_cache")
def test_runner_publishes_the_status_through_diagnostics():
    coord = _coord()
    runner = coord.ems_shadow
    assert runner.recovery_status is None
    asyncio.run(runner.async_run(coord, RUNNER_NOW, _view_at(SOC_KWH)))
    block = runner.diagnostics()["reserve_recovery"]
    assert set(block) == KEYS | {
        "recovery_steps",
        "current_reason_key",
        "remaining_budget_kwh",
    }
    assert block["active"] is True and block["charge_only"] is True
    assert block["budget_kwh"] == pytest.approx(SHORTFALL)
    assert block["measured_soc_kwh"] == pytest.approx(SOC_KWH)
    assert block["floor_kwh"] == pytest.approx(MIN_KWH)
    assert isinstance(block["recovery_steps"], int)
    assert block["current_reason_key"] in ("reserve_recovery_buy", None)
    assert isinstance(block["remaining_budget_kwh"], float)
    for key, value in block.items():
        if key != "current_reason_key":
            assert isinstance(value, (bool, int, float))
    # A pack inside its window: recovery is closed, and the status follows it.
    asyncio.run(runner.async_run(coord, RUNNER_NOW, _view_at(MIN_KWH + 3.0)))
    block = runner.diagnostics()["reserve_recovery"]
    assert block["active"] is False and block["budget_kwh"] == 0.0


async def test_runner_context_from_the_problem():
    from custom_components.alpha_ems_manager.ems_runner import _recovery_context

    problem, status = await _status()
    ctx = _recovery_context(problem)
    assert ctx is not None
    assert ctx.floor_kwh == pytest.approx(status["floor_kwh"])
    assert ctx.shortfall_kwh == pytest.approx(1.0)
    assert ctx.soc_start_kwh == pytest.approx(1.0)


@pytest.mark.parametrize("kw", [{"grid": False}, {"path": False}, {"soc": 2.0}])
async def test_runner_context_is_none_without_shortfall(kw):
    from custom_components.alpha_ems_manager.ems_runner import _recovery_context

    problem, _ = await _status(**kw)
    assert _recovery_context(problem) is None
