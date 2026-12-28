"""Smoke tests for the synthetic FakeAlphaEss and its ScenarioRunner."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_ENABLE,
    DISPATCH_MODE_SELECT,
    DISPATCH_POWER,
    DISPATCH_PV_SWITCH,
)

from .fakes import FakeAlphaEss, ScenarioRunner


async def _arm(hass: HomeAssistant, power=-3.0, duration=30.0, cutoff=20.0):
    await hass.services.async_call(
        "input_number",
        "set_value",
        {"entity_id": DISPATCH_POWER, "value": power},
        blocking=True,
    )
    await hass.services.async_call(
        "input_number",
        "set_value",
        {"entity_id": DISPATCH_CUTOFF_SOC, "value": cutoff},
        blocking=True,
    )
    await hass.services.async_call(
        "input_number",
        "set_value",
        {"entity_id": DISPATCH_DURATION, "value": duration},
        blocking=True,
    )
    await hass.services.async_call(
        "input_boolean", "turn_on", {"entity_id": DISPATCH_ENABLE}, blocking=True
    )


async def test_writes_are_recorded_and_read_back(hass: HomeAssistant) -> None:
    fake = FakeAlphaEss(hass)
    await _arm(hass)
    await hass.services.async_call(
        "input_boolean", "turn_off", {"entity_id": DISPATCH_PV_SWITCH}, blocking=True
    )
    back = fake.read_back()
    assert back[DISPATCH_POWER] == -3.0
    assert back[DISPATCH_DURATION] == 30.0
    assert back[DISPATCH_CUTOFF_SOC] == 20.0
    assert back[DISPATCH_PV_SWITCH] is False
    assert hass.states.get(DISPATCH_POWER).state == "-3.0"
    assert fake.inverter_mode() == "dispatch"


async def test_write_counts_per_register(hass: HomeAssistant) -> None:
    fake = FakeAlphaEss(hass)
    await _arm(hass)
    await _arm(hass, power=2.0)
    assert fake.writes(DISPATCH_POWER) == 2
    assert fake.writes(DISPATCH_CUTOFF_SOC) == 2
    assert fake.total_writes == 6


async def test_duration_expiry_falls_back_to_self_consumption(
    hass: HomeAssistant,
) -> None:
    fake = FakeAlphaEss(hass)
    await _arm(hass, duration=30.0)
    fake.advance(29)
    assert fake.inverter_mode() == "dispatch"
    fake.advance(1)
    assert fake.inverter_mode() == "self_consumption"


async def test_expire_helper(hass: HomeAssistant) -> None:
    fake = FakeAlphaEss(hass)
    await _arm(hass)
    fake.expire()
    assert fake.inverter_mode() == "self_consumption"


async def test_cutoff_soc_alone_does_not_end_dispatch(hass: HomeAssistant) -> None:
    fake = FakeAlphaEss(hass)
    await _arm(hass, cutoff=20.0, duration=60.0)
    fake.advance(15, soc=20.0)
    fake.advance(0, soc=5.0)
    assert fake.inverter_mode() == "dispatch"


async def test_restart_keeps_registers_and_rebuilds_ha_state(
    hass: HomeAssistant,
) -> None:
    fake = FakeAlphaEss(hass)
    await _arm(hass)
    hass.states.async_remove(DISPATCH_POWER)  # HA state lost on restart
    assert hass.states.get(DISPATCH_POWER) is None
    fake.restart_ha(hass)
    assert hass.states.get(DISPATCH_POWER).state == "-3.0"
    assert fake.read_back()[DISPATCH_DURATION] == 30.0
    assert fake.inverter_mode() == "dispatch"


async def test_scenario_runner_steps_quarters(hass: HomeAssistant) -> None:
    fake = FakeAlphaEss(hass)
    await _arm(hass, duration=30.0)
    runner = ScenarioRunner(fake)
    seen = []
    first = runner.step_quarter(
        {"price": 0.1}, on_quarter=lambda f, i, d: seen.append((i, d))
    )
    second = runner.step_quarter({"price": 0.2}, soc=15.0)
    third = runner.step_quarter()
    assert seen == [(0, {"price": 0.1})]
    assert [first["mode"], second["mode"], third["mode"]] == [
        "dispatch",
        "self_consumption",
        "self_consumption",
    ]
    assert fake.elapsed_minutes == 45
    assert [r["quarter"] for r in runner.history] == [0, 1, 2]
    assert second["inputs"] == {"price": 0.2}


async def test_house_load_drains_soc(hass: HomeAssistant) -> None:
    fake = FakeAlphaEss(hass)
    fake.house_load_kw = 1.0
    fake.advance(60)
    assert fake.soc == pytest.approx(50.0 - 1.0 / fake.battery_capacity_kwh * 100)


async def test_defaults_leave_soc_fixed(hass: HomeAssistant) -> None:
    fake = FakeAlphaEss(hass)
    fake.advance(60)
    assert fake.soc == 50.0


async def test_charge_dispatch_raises_soc_and_clamps(hass: HomeAssistant) -> None:
    fake = FakeAlphaEss(hass)
    await _arm(hass, power=-2.0, duration=60.0)
    fake.advance(30)
    assert fake.soc == pytest.approx(60.0)
    fake.advance(30)
    assert fake.soc == pytest.approx(70.0)
    fake.soc = 95.0
    await _arm(hass, power=-5.0, duration=60.0)
    fake.advance(60)
    assert fake.soc == 100.0


async def test_discharge_dispatch_lowers_soc(hass: HomeAssistant) -> None:
    fake = FakeAlphaEss(hass)
    await _arm(hass, power=3.0, duration=60.0)
    fake.advance(60)
    assert fake.soc == pytest.approx(20.0)


async def test_house_load_resumes_after_dispatch_expires(
    hass: HomeAssistant,
) -> None:
    fake = FakeAlphaEss(hass)
    fake.house_load_kw = 1.0
    await _arm(hass, power=-2.0, duration=30.0)
    fake.advance(60)  # 30 min charging at 2 kW, 30 min house load at 1 kW
    assert fake.soc == pytest.approx(50.0 + 10.0 - 5.0)


async def test_cutoff_enforced_stops_discharge(hass: HomeAssistant) -> None:
    fake = FakeAlphaEss(hass)
    fake.house_load_kw = 1.0
    fake.cutoff_enforced = True
    fake.soc = 10.0  # at the default cutoff register (10)
    fake.advance(60)
    assert fake.soc == 10.0
    fake.soc = 12.0
    fake.advance(60)  # would reach 2 %; held at the cutoff
    assert fake.soc == 10.0


async def test_cutoff_not_enforced_by_default(hass: HomeAssistant) -> None:
    fake = FakeAlphaEss(hass)
    fake.house_load_kw = 1.0
    fake.soc = 10.0
    fake.advance(60)
    assert fake.soc == pytest.approx(0.0)


async def test_soc_clamped_at_zero(hass: HomeAssistant) -> None:
    fake = FakeAlphaEss(hass)
    fake.house_load_kw = 5.0
    fake.soc = 5.0
    fake.advance(60)
    assert fake.soc == 0.0


async def test_explicit_soc_wins(hass: HomeAssistant) -> None:
    fake = FakeAlphaEss(hass)
    fake.house_load_kw = 5.0
    await _arm(hass, power=-3.0, duration=60.0)
    fake.advance(30, soc=42.0)
    assert fake.soc == 42.0


async def test_external_reset_helpers(hass: HomeAssistant) -> None:
    fake = FakeAlphaEss(hass)
    await _arm(hass, power=-3.0, duration=60.0, cutoff=20.0)
    counts = dict(fake.write_counts)
    log = list(fake.write_log)
    before = fake.read_back()
    fake.external_reset_helpers()
    after = fake.read_back()
    assert after[DISPATCH_DURATION] == 5.0
    assert after[DISPATCH_CUTOFF_SOC] == 4.0
    for key in (DISPATCH_POWER, DISPATCH_PV_SWITCH, DISPATCH_MODE_SELECT):
        assert after[key] == before[key]
    assert dict(fake.write_counts) == counts
    assert fake.write_log == log
    assert fake.inverter_mode() == "dispatch"
    assert hass.states.get(DISPATCH_DURATION).state == "5.0"
    assert hass.states.get(DISPATCH_CUTOFF_SOC).state == "4.0"
    assert hass.states.get(DISPATCH_ENABLE).state == "on"

    fake.external_reset_helpers(duration=10, cutoff=6)
    assert fake.read_back()[DISPATCH_DURATION] == 10.0


async def test_conversion_efficiency_is_opt_in_and_lossy(hass: HomeAssistant) -> None:
    fake = FakeAlphaEss(hass)
    fake.battery_capacity_kwh = 10.0
    fake.soc = 50.0
    # Default (lossless): 1 kW charged for an hour stores 1 kWh = 10 %.
    await _arm(hass, power=-1.0, duration=60.0)
    fake.advance(60)
    assert fake.soc == pytest.approx(60.0)

    fake.charge_efficiency = 0.9
    fake.discharge_efficiency = 0.8
    fake.soc = 50.0
    fake.elapsed_minutes = 0.0
    fake.advance(60)  # charge: less reaches the pack
    assert fake.soc == pytest.approx(59.0)

    await _arm(hass, power=1.0, duration=60.0)
    fake.soc = 50.0
    fake.advance(60)  # discharge: the pack gives up more than the AC side gets
    assert fake.soc == pytest.approx(50.0 - 10.0 / 0.8)


async def test_mode_options_are_published_only_when_set(hass: HomeAssistant) -> None:
    fake = FakeAlphaEss(hass)
    assert "options" not in hass.states.get(DISPATCH_MODE_SELECT).attributes
    fake.mode_options = ("State of Charge Control (2)",)
    fake.write(DISPATCH_MODE_SELECT, "State of Charge Control (2)")
    state = hass.states.get(DISPATCH_MODE_SELECT)
    assert state.attributes["options"] == ["State of Charge Control (2)"]
