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
)
from custom_components.alpha_ems_manager.const import FLOOR_HOLD_RENEW_MINUTES

from .fakes.alphaess import (
    DISPATCH_ACTIVE,
    OFF_GRID_SERVING_MODES_DEFAULT,
    SELF_CONSUMPTION,
)
from .test_floor_enforcement_own_mode import (
    _DISPATCH_ENTITIES,
    _STATES,
    NOW,
    _coordinator,
    _fake,
    _snapshot,
)

MAX_DISCHARGE_KW = 5.0  # synthetic installation limit

# UNCONFIRMED until the physical grid-off test: the fake's backup behaviour per
# dispatch mode. Both assumptions are run; the safe expectation must hold under
# each. The cutoff values below are synthetic, never the owner's real setting.
_BACKUP_ASSUMPTIONS = [
    pytest.param(OFF_GRID_SERVING_MODES_DEFAULT, id="only-self-consumption-serves"),
    pytest.param(
        frozenset({SELF_CONSUMPTION, DISPATCH_ACTIVE}), id="every-mode-serves"
    ),
]


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_restart_mid_dispatch_resumes_the_hold_without_a_gap(
    hass: HomeAssistant, reserve, floor
) -> None:
    fake = _fake(hass)
    first = _coordinator(hass, reserve)
    await first._async_enforce_floor_hold(NOW, _snapshot(hass))
    fake.advance(2)  # beta.77.1: the dead-man is 180 s, not 20 minutes
    assert fake.inverter_mode() == "dispatch"
    # HA restarts mid-dispatch: memory is gone, the dispatch is still running.
    restarted = _coordinator(hass, reserve)
    result = await restarted._async_enforce_floor_hold(
        NOW + timedelta(minutes=2), _snapshot(hass)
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


@pytest.mark.parametrize("serving_modes", _BACKUP_ASSUMPTIONS)
@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_a_real_outage_uses_the_reserve_within_max_discharge(
    hass: HomeAssistant, reserve, floor, serving_modes
) -> None:
    """The EMS does not write during an outage and stops a running hold.

    Model (fake, opt-in): with the grid down the inverter serves the house load
    from the battery, never above ``max_discharge_kw``, and a dispatch cutoff
    stops it. **Which modes serve the house at grid-off is UNCONFIRMED until the
    physical grid-off test**: the scenario runs under both assumptions (only
    self-consumption, or every mode). A hold at the cutoff may hold the battery
    at rest (constant mode without discharge), so on an active outage the hold
    is stopped once and nothing is written afterwards, whatever the assumption;
    the inverter's own cutoff stays in force.
    """
    fake = _fake(hass)
    fake.soc = 60.0
    fake.house_load_kw = 4.0
    fake.max_discharge_kw = MAX_DISCHARGE_KW
    fake.cutoff_enforced = True
    fake.off_grid_serving_modes = serving_modes
    coord = _coordinator(hass, reserve)
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert fake.inverter_mode() == "dispatch"
    # The grid is up: the hold keeps the battery at the cutoff, nothing drains.
    fake.advance(2)
    assert fake.soc == 60.0
    # The outage is confirmed: the running hold is stopped at once.
    fake.off_grid = True
    coord._outage_active = True
    await coord._async_outage_stop(NOW + timedelta(minutes=1), _snapshot(hass))
    assert fake.inverter_mode() == "self_consumption"
    assert coord._floor_hold is None
    writes_after_stop = len(fake.write_log)
    max_step_percent = MAX_DISCHARGE_KW * 10 / 60 / fake.battery_capacity_kwh * 100
    for minute in range(11, 311, 10):
        before = fake.soc
        fake.advance(10)
        assert before - fake.soc <= max_step_percent + 1e-9
        now = NOW + timedelta(minutes=minute)
        await coord._async_outage_stop(now, _snapshot(hass))
        await coord._async_renew_floor_hold(now, _snapshot(hass))
        result = await coord._async_enforce_floor_hold(now, _snapshot(hass))
        assert result == const.FLOOR_ENFORCE_OUTAGE
    # Nothing was written after the single stop, and it never wrote a power.
    assert len(fake.write_log) == writes_after_stop
    assert fake.inverter_mode() == "self_consumption"
    assert all(
        value == 0.0 for entity, value in fake.write_log if entity == DISPATCH_POWER
    )
    assert {entity for entity, _ in fake.write_log} <= _DISPATCH_ENTITIES
    # Nothing was written below the read-back cutoff, under either assumption.
    cutoff = float(fake.read_back()[DISPATCH_CUTOFF_SOC])
    assert all(
        value >= cutoff
        for entity, value in fake.write_log
        if entity == DISPATCH_CUTOFF_SOC
    )
    assert fake.soc >= min(cutoff, 60.0) - 1e-9


def test_the_backup_assumption_is_explicit_and_defaults_to_self_consumption() -> None:
    assert frozenset({SELF_CONSUMPTION}) == OFF_GRID_SERVING_MODES_DEFAULT
    assert DISPATCH_ACTIVE not in OFF_GRID_SERVING_MODES_DEFAULT
