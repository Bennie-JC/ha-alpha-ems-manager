"""An external helper reset must not cut the next charge campaign short.

Synthetic values only. A fake AlphaESS holds the dispatch registers; the steps
are the real builders the coordinator composes (arm, sustain, floor-hold renewal)
applied through the fake's services, so the registers read back are the evidence,
not which code path ran.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DEADMAN_MINUTES,
    DISPATCH_DURATION,
    DISPATCH_MODE_LABELS,
    DISPATCH_MODE_SELECT,
    DISPATCH_MODE_SOC_CONTROL,
    DISPATCH_POWER,
    dispatch_mode_step,
    is_own_deadman_minutes,
    plan_dispatch_arm,
    plan_dispatch_cutoff,
    plan_dispatch_power,
    plan_dispatch_rearm,
)
from custom_components.alpha_ems_manager.dispatch import deadman_minutes

from .dispatch_labels import STANDARD_MODE_LABELS
from .test_floor_enforcement_own_mode import (
    _DISPATCH_ENTITIES,
    NOW,
    _coordinator,
    _fake,
    _reserve,
    _snapshot,
)

POWER_KW = -4.0  # charge, signed as raw Dispatch takes it
CUTOFF = 70
MODE_LABEL = DISPATCH_MODE_LABELS[DISPATCH_MODE_SOC_CONTROL]
_RESET_DURATION = 5.0
_RESET_CUTOFF = 4.0


async def _apply(hass: HomeAssistant, steps) -> None:
    for step in steps:
        data = {"entity_id": step.entity_id}
        if step.option is not None:
            data["option"] = step.option
        elif step.value is not None:
            data["value"] = step.value
        await hass.services.async_call(step.domain, step.service, data, blocking=True)


async def _arm(hass: HomeAssistant, fake) -> None:
    await _apply(
        hass,
        plan_dispatch_arm(
            mode=DISPATCH_MODE_SOC_CONTROL,
            power_kw=POWER_KW,
            cutoff_soc_percent=CUTOFF,
            duration_minutes=deadman_minutes(None),
            mode_labels=STANDARD_MODE_LABELS,
        ),
    )


async def _sustain(hass: HomeAssistant, fake) -> None:
    """The sustain as the coordinator composes it: mode, power, the cutoff, then
    the alternating dead-man (P-1033: all volatile registers every renewal)."""
    steps = (dispatch_mode_step(DISPATCH_MODE_SOC_CONTROL, STANDARD_MODE_LABELS),)
    steps += plan_dispatch_power(POWER_KW)
    steps += plan_dispatch_cutoff(CUTOFF)
    steps += plan_dispatch_rearm(deadman_minutes(fake.registers[DISPATCH_DURATION]))
    await _apply(hass, steps)


def _reset_register(fake, entity_id: str, value) -> None:
    fake.registers[entity_id] = value
    fake._publish()


def _assert_only_dispatch_writes(fake) -> None:
    written = {entity for entity, _ in fake.write_log}
    assert written <= _DISPATCH_ENTITIES
    assert not any(e.endswith("max_feed_to_grid") for e in written)


async def test_case1_next_campaign_rewrites_everything_and_reaches_target(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    fake.battery_capacity_kwh = 10.0
    await _arm(hass, fake)
    assert fake.inverter_mode() == "dispatch"
    # The first campaign ends; HA restarts; an outside automation resets helpers.
    fake.expire()
    fake.restart_ha(hass)
    fake.external_reset_helpers(_RESET_DURATION, _RESET_CUTOFF)
    assert fake.registers[DISPATCH_DURATION] == _RESET_DURATION
    assert fake.registers[DISPATCH_CUTOFF_SOC] == _RESET_CUTOFF

    await _arm(hass, fake)
    registers = fake.read_back()
    assert registers[DISPATCH_MODE_SELECT] == MODE_LABEL
    assert registers[DISPATCH_POWER] == POWER_KW
    assert registers[DISPATCH_CUTOFF_SOC] == float(CUTOFF)
    assert registers[DISPATCH_DURATION] == float(deadman_minutes(None))

    fake.soc = 50.0
    # beta.77.1: the dead-man is 180 s, so the run is sustained on every 60 s tick
    # for two quarters instead of once per quarter.
    for _ in range(2):
        for _minute in range(15):
            await _sustain(hass, fake)
            fake.advance(1)
        assert fake.inverter_mode() == "dispatch"
    # Thirty minutes (far past the 5 minute reset value) it kept dispatching, with
    # the timer re-armed every minute, and the target is reached.
    assert fake.elapsed_minutes <= max(DISPATCH_DEADMAN_MINUTES)
    assert fake.soc == pytest.approx(70.0)
    _assert_only_dispatch_writes(fake)


async def test_case2_sustain_rewrites_a_reset_duration_and_cutoff(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    await _arm(hass, fake)
    fake.advance(10)
    fake.external_reset_helpers(_RESET_DURATION, _RESET_CUTOFF)
    await _sustain(hass, fake)
    registers = fake.read_back()
    assert registers[DISPATCH_CUTOFF_SOC] == float(CUTOFF)
    # The dead-man alternation overwrites the reset duration with a real one.
    assert registers[DISPATCH_DURATION] == float(deadman_minutes(None))
    assert fake.inverter_mode() == "dispatch"
    _assert_only_dispatch_writes(fake)


async def test_case2_floor_hold_renewal_rewrites_a_reset_duration_and_cutoff(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, _reserve(10, 30))
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert fake.registers[DISPATCH_CUTOFF_SOC] == 31.0
    fake.external_reset_helpers(_RESET_DURATION, _RESET_CUTOFF)
    later = NOW + timedelta(minutes=const.FLOOR_HOLD_RENEW_MINUTES + 1)
    await coord._async_renew_floor_hold(later, _snapshot(hass))
    registers = fake.read_back()
    assert registers[DISPATCH_CUTOFF_SOC] == 31.0
    assert registers[DISPATCH_DURATION] != _RESET_DURATION
    assert is_own_deadman_minutes(registers[DISPATCH_DURATION])
    assert fake.inverter_mode() == "dispatch"
    _assert_only_dispatch_writes(fake)


@pytest.mark.parametrize(
    ("entity_id", "reset_value", "expected"),
    [
        pytest.param(
            DISPATCH_POWER,
            0.0,
            POWER_KW,
            id="power",
        ),
        pytest.param(
            DISPATCH_MODE_SELECT,
            DISPATCH_MODE_LABELS[6],
            MODE_LABEL,
            id="mode",
        ),
    ],
)
async def test_case3_sustain_repairs_a_reset_power_or_mode_register(
    hass: HomeAssistant, entity_id, reset_value, expected
) -> None:
    fake = _fake(hass)
    await _arm(hass, fake)
    fake.advance(10)
    _reset_register(fake, entity_id, reset_value)
    await _sustain(hass, fake)
    assert fake.read_back()[entity_id] == expected
