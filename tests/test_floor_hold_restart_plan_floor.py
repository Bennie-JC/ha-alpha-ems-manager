"""After a restart the floor hold is never written below the plan reserve.

Synthetic values only. While the plan data is still loading (the first cycles
after an HA restart) the plan floor reads as ``None``. That used to be taken for
"no floor applies": the renewal ended the hold and wrote the resting values,
i.e. the read-back inverter cutoff (10), below the reserve the hold was written
for (the 13.09 plan floor rounds up to 15, the one rounding rule of the reserve).
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.alphaess_device import DISPATCH_CUTOFF_SOC

from .test_floor_enforcement_lp_steering import _lp
from .test_floor_enforcement_own_mode import NOW, _fake, _reserve, _snapshot


async def _held_then_restarted(hass: HomeAssistant):
    fake = _fake(hass)
    coord = _lp(hass, _reserve(10, 13.09), soc=12.4)
    assert (
        await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
        == const.FLOOR_ENFORCE_WRITTEN
    )
    assert coord._floor_hold[0] == 15  # ceil(13.09) + 1
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == 15.0
    # Restart: the hold is restored from storage, the plan is not computed yet.
    coord.data = {}
    return fake, coord


async def test_renewal_while_the_plan_is_loading_keeps_the_floor(
    hass: HomeAssistant,
) -> None:
    fake, coord = await _held_then_restarted(hass)
    later = NOW + timedelta(minutes=const.FLOOR_HOLD_RENEW_MINUTES + 1)
    await coord._async_renew_floor_hold(later, _snapshot(hass))
    assert coord._floor_hold is not None
    assert coord._floor_hold[0] >= 15
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] >= 15.0
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] >= coord._discharge_cutoff_readback()


async def test_a_known_plan_with_no_floor_does_not_keep_the_hold(
    hass: HomeAssistant,
) -> None:
    from types import SimpleNamespace

    _, coord = await _held_then_restarted(hass)
    coord.data = {"battery_plan": SimpleNamespace(reserve=_reserve(2, None))}
    # The plan is known and says no floor applies: only then may the hold end.
    assert coord._held_floor_percent() is None


async def test_no_recorded_hold_and_no_plan_writes_nothing(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _lp(hass, _reserve(10, 13.09), soc=12.4)
    coord.data = {}
    writes = fake.total_writes
    result = await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert result == const.FLOOR_ENFORCE_NO_FLOOR
    assert fake.total_writes == writes


@pytest.mark.parametrize("plan_loading", [True, False])
def test_the_held_floor_is_never_below_the_readback(
    hass: HomeAssistant, plan_loading
) -> None:
    coord = _lp(hass, _reserve(10, 13.09), soc=12.4)
    _fake(hass)
    coord._floor_hold = (15, NOW)
    if plan_loading:
        coord.data = {}
    held = coord._held_floor_percent()
    assert held is not None
    assert held >= coord._discharge_cutoff_readback()
    assert held >= 15


# ---------------------------------------------------------------------------
# Stop and renew paths with no recorded hold and the plan still loading: the
# active dispatch cutoff is never lowered (highest safe value), and the normal
# path decides once the plan is known.
# ---------------------------------------------------------------------------


def _stop_coordinator(sent: list):
    from .test_alphaess_extended_dispatch import _coordinator

    coord = _coordinator(sent, const.EXECUTION_INTENT_GRID_CHARGE)
    coord._discharge_cutoff_readback = lambda: 10
    coord._floor_hold = None
    coord._read_soc_percent = lambda: 12.4  # near the floor: the hold applies
    coord.data = {}  # plan still loading
    return coord


def _active(cutoff: float):
    from types import SimpleNamespace

    return SimpleNamespace(
        dispatch_active=True,
        dispatch_duration_minutes=20.0,
        dispatch_cutoff_percent=cutoff,
    )


def _cutoffs(written) -> list[float]:
    return [
        step.value
        for steps in written
        for step in steps
        if step.entity_id == DISPATCH_CUTOFF_SOC
    ]


def _recording(coord) -> list:
    written: list = []
    base = coord._async_send_locked

    async def send(steps, *, now, verify):
        written.append(steps)
        return await base(steps, now=now, verify=verify)

    coord._async_send_locked = send
    return written


@pytest.mark.parametrize("scope", [const.STOP_SCOPE_ROW, const.STOP_SCOPE_CAMPAIGN])
async def test_a_stop_while_the_plan_loads_holds_the_active_cutoff(scope) -> None:
    from custom_components.alpha_ems_manager.alphaess_device import (
        plan_dispatch_floor_hold,
        plan_dispatch_stop,
    )

    coord = _stop_coordinator([])
    written = _recording(coord)
    await coord._async_stop_dispatch(NOW, _active(35.0), "row", scope=scope)
    assert written[0] == plan_dispatch_stop()
    # Not the resting cleanup at the read-back (10): a hold at the active cutoff.
    # A legacy 20-minute reading alternates to the first current dead-man (3 min).
    assert written[1] == plan_dispatch_floor_hold(35, 3.0)
    assert min(_cutoffs(written)) >= 35.0
    assert coord._floor_hold is not None and coord._floor_hold[0] == 35


async def test_an_abort_while_the_plan_loads_never_lowers_the_cutoff() -> None:
    coord = _stop_coordinator([])
    written = _recording(coord)
    await coord._async_stop_dispatch(
        NOW, _active(35.0), "safety", scope=const.STOP_SCOPE_ABORT
    )
    assert _cutoffs(written) == [35.0]


async def test_a_stop_below_the_inverter_cutoff_uses_the_readback() -> None:
    coord = _stop_coordinator([])
    written = _recording(coord)
    await coord._async_stop_dispatch(
        NOW, _active(4.0), "row", scope=const.STOP_SCOPE_ROW
    )
    assert min(_cutoffs(written)) >= 10.0


async def test_a_known_plan_keeps_the_resting_cleanup_at_the_readback() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.alphaess_device import (
        plan_dispatch_cleanup,
    )

    coord = _stop_coordinator([])
    coord.data = {"battery_plan": SimpleNamespace(reserve=_reserve(2, None))}
    written = _recording(coord)
    await coord._async_stop_dispatch(
        NOW, _active(35.0), "row", scope=const.STOP_SCOPE_ROW
    )
    assert written[1] == plan_dispatch_cleanup(10)
    assert coord._resting_cutoff(_active(35.0)) == 10


def test_the_resting_cutoff_never_lowers_the_register_while_the_plan_loads() -> None:
    coord = _stop_coordinator([])
    assert coord._resting_cutoff(_active(35.0)) == 35
    assert coord._resting_cutoff(_active(4.0)) == 10
    assert coord._resting_cutoff(_active(float("nan"))) == 10
    assert coord._resting_cutoff(None) == 10


async def test_once_the_plan_is_known_the_hold_moves_to_the_plan_floor(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _lp(hass, _reserve(10, 34), soc=33.0)
    assert (
        await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
        == const.FLOOR_ENFORCE_WRITTEN
    )
    assert coord._floor_hold[0] == 35
    # The plan arrives with a lower floor: the renewal re-sends it at once.
    from types import SimpleNamespace

    coord.data = {"battery_plan": SimpleNamespace(reserve=_reserve(10, 13.09))}
    coord._read_soc_percent = lambda: 16.0  # within the re-arm margin of 15
    await coord._async_renew_floor_hold(NOW + timedelta(minutes=1), _snapshot(hass))
    assert coord._floor_hold[0] == 15
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == 15.0
