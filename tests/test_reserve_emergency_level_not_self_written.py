"""The emergency level is the resolved reserve, never the writer's own value.

Synthetic data only. The discharge cutoff the inverter reports is, with the
managed backup reserve, the integration's own write. It must not become the
floor of the emergency level: after a financial raise ends, the writer returns
to the resolved emergency reserve, not to the raised value it wrote itself.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import alphaess_device as device
from custom_components.alpha_ems_manager.diagnostics import backup_reserve_block

from .test_managed_reserve_floor_loop import MANAGED, _coordinator, _Hub

REGISTER = device.BACKUP_RESERVE_WRITE_REGISTER


def _raise(target: float):
    def handover(now):
        return {
            "financial_target": target,
            "financial_until": time.monotonic() + 3600.0,
            "soc_pct": target + 5.0,
        }

    return handover


def _setup(read_back: int, reserve: float | None, **kw):
    hub, store = _Hub(read_back), {}
    coord = _coordinator(hub, MANAGED, store)
    coord._reserve_percent_now = lambda: reserve
    coord._financial_reserve_handover = kw.get("handover", lambda now: {})
    return hub, coord


async def _step(coord) -> None:
    await coord._async_backup_reserve_step(dt_util.now())


async def test_a_self_written_81_read_back_returns_to_the_resolved_40() -> None:
    hub, coord = _setup(81, 40.0)
    await _step(coord)
    assert hub.writes == [(REGISTER, 40)]
    assert coord.backup_reserve.target_pct == 40


async def test_a_raise_holds_then_ends_in_the_first_step_at_the_resolved_level() -> (
    None
):
    hub, coord = _setup(40, 40.0, handover=_raise(81.0))
    await _step(coord)
    assert hub.writes[-1] == (REGISTER, 81)
    assert coord.backup_reserve.target_source == "financial"
    await _step(coord)  # still active: stays at the raise level
    assert hub.writes[-1] == (REGISTER, 81)
    assert len(hub.writes) == 1
    coord._financial_reserve_handover = lambda now: {}  # the raise has ended
    await _step(coord)
    assert hub.writes[-1] == (REGISTER, 40)
    assert hub.value == 40
    block = backup_reserve_block(coord.backup_reserve)
    assert block["emergency_level"] == block["resolved_level"] == 40
    assert block["target_pct"] == 40


async def test_a_higher_resolved_level_than_the_read_back_is_written() -> None:
    hub, coord = _setup(60, 80.0)
    await _step(coord)
    assert hub.writes == [(REGISTER, 80)]


async def test_a_grid_outage_never_lowers_the_reserve() -> None:
    hub, coord = _setup(81, 40.0)
    coord._outage_active = True
    await _step(coord)
    assert hub.writes == []
    assert hub.value == 81


@pytest.mark.parametrize("reserve", [0.0, 3.0])
async def test_the_written_value_is_never_below_ten(reserve) -> None:
    hub, coord = _setup(81, reserve)
    await _step(coord)
    assert hub.writes == [(REGISTER, device.BACKUP_RESERVE_MIN)]
    assert hub.writes[-1][1] >= 10


async def test_diagnostics_emergency_level_is_the_resolved_level() -> None:
    hub, coord = _setup(81, 40.0)
    await _step(coord)
    block = backup_reserve_block(coord.backup_reserve)
    assert block["emergency_level"] == block["resolved_level"] == 40
