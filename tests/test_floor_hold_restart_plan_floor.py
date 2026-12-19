"""After a restart the floor hold is never written below the plan reserve.

Synthetic values only. While the plan data is still loading (the first cycles
after an HA restart) the plan floor reads as ``None``. That used to be taken for
"no floor applies": the renewal ended the hold and wrote the resting values,
i.e. the read-back inverter cutoff (10), below the reserve the hold was written
for (the 13.09 plan floor rounds up to 15, the one rounding rule of the reserve).
"""

from __future__ import annotations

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
