"""Safe behaviour on restart, expiry, missing plan, fallback and outage (#1838).

Fake-backed, synthetic values only. The mechanism is the volatile dispatch floor
hold (renewed by ``_async_renew_floor_hold``, started by
``_async_enforce_floor_hold``). **No persistent safety-net cutoff exists**: after
HA or communication loss the dispatch simply expires, and the renewed hold up to
its expiry is the only protection. Every scenario runs over the three
emergency-reserve states and writes volatile dispatch registers only.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_POWER,
    device_cutoff_percent,
)
from custom_components.alpha_ems_manager.const import FLOOR_HOLD_RENEW_MINUTES

from .test_floor_enforcement_own_mode import (
    _DISPATCH_ENTITIES,
    _STATES,
    NOW,
    _coordinator,
    _fake,
    _snapshot,
)

MAX_DISCHARGE_KW = 5.0  # synthetic installation limit


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_restart_mid_dispatch_resumes_the_hold_without_a_gap(
    hass: HomeAssistant, reserve, floor
) -> None:
    fake = _fake(hass)
    first = _coordinator(hass, reserve)
    await first._async_enforce_floor_hold(NOW, _snapshot(hass))
    fake.advance(10)
    assert fake.inverter_mode() == "dispatch"
    # HA restarts mid-dispatch: memory is gone, the dispatch is still running.
    restarted = _coordinator(hass, reserve)
    result = await restarted._async_enforce_floor_hold(
        NOW + timedelta(minutes=10), _snapshot(hass)
    )
    assert result == const.FLOOR_ENFORCE_WRITTEN
    assert fake.inverter_mode() == "dispatch"
    registers = fake.read_back()
    assert registers[DISPATCH_CUTOFF_SOC] == float(floor)
    assert registers[DISPATCH_POWER] == 0.0


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_an_external_reset_is_repaired_by_the_renewal(
    hass: HomeAssistant, reserve, floor
) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, reserve)
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    fake.external_reset_helpers()
    later = NOW + timedelta(minutes=FLOOR_HOLD_RENEW_MINUTES + 1)
    await coord._async_renew_floor_hold(later, _snapshot(hass))
    registers = fake.read_back()
    assert registers[DISPATCH_CUTOFF_SOC] == float(floor)
    assert fake.inverter_mode() == "dispatch"


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_the_renewal_keeps_the_hold_alive_past_the_first_expiry(
    hass: HomeAssistant, reserve, floor
) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, reserve)
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    for step in range(1, 10):
        fake.advance(FLOOR_HOLD_RENEW_MINUTES)
        t = NOW + timedelta(minutes=step * FLOOR_HOLD_RENEW_MINUTES)
        await coord._async_renew_floor_hold(t, _snapshot(hass))
        assert fake.inverter_mode() == "dispatch"
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == float(floor)


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_communication_loss_ends_with_the_expiry_and_the_hold_returns(
    hass: HomeAssistant, reserve, floor
) -> None:
    """No safety net: with nobody renewing, the dispatch just expires."""
    fake = _fake(hass)
    coord = _coordinator(hass, reserve)
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    fake.expire()
    assert fake.inverter_mode() == "self_consumption"
    # Contact returns: the whole hold is written again at once.
    await coord._async_renew_floor_hold(NOW + timedelta(hours=2), _snapshot(hass))
    assert fake.inverter_mode() == "dispatch"
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == float(floor)


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_no_plan_row_and_fallback_hold_at_the_floor(
    hass: HomeAssistant, reserve, floor
) -> None:
    """``lp_missing`` / fallback: the reserve plan stays, no LP result needed."""
    fake = _fake(hass)
    coord = _coordinator(hass, reserve)
    coord.data = {"battery_plan": SimpleNamespace(reserve=reserve)}  # no LP keys
    result = await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert result == const.FLOOR_ENFORCE_WRITTEN
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == float(floor)
    assert fake.read_back()[DISPATCH_POWER] == 0.0


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_a_real_outage_lowers_the_cutoff_and_never_caps_discharge(
    hass: HomeAssistant, reserve, floor
) -> None:
    """The hold does not block the emergency path.

    During a confirmed outage the cutoff falls to the protection floor, so the
    reserve above it is usable. The hold never writes a discharge power: the
    power register stays 0 (no cap or forced discharge above ``max_discharge_kw``
    is ever written) and only volatile dispatch registers are touched.
    """
    fake = _fake(hass)
    fake.house_load_kw = 1.0
    fake.cutoff_enforced = True
    coord = _coordinator(hass, reserve)
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    protection = device_cutoff_percent(reserve.configured_min_soc_percent)
    from custom_components.alpha_ems_manager.battery import BatteryReserve

    outage = BatteryReserve(
        configured_min_soc_percent=reserve.configured_min_soc_percent,
        effective_min_soc_percent=reserve.configured_min_soc_percent,
        source=const.RESERVE_CONFIGURED,
        discharge_floor_percent=None,
    )
    coord.data = {"battery_plan": SimpleNamespace(reserve=outage)}
    await coord._async_renew_floor_hold(NOW + timedelta(minutes=1), _snapshot(hass))
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == float(protection)
    assert protection <= floor
    assert all(
        value <= MAX_DISCHARGE_KW
        for entity, value in fake.write_log
        if entity == DISPATCH_POWER
    )
    assert {entity for entity, _ in fake.write_log} <= _DISPATCH_ENTITIES
