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
