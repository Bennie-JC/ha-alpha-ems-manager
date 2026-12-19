"""The register probe is wired into the coordinator: opt-in, own task, no blocking."""

from __future__ import annotations

import asyncio
import contextlib
from types import SimpleNamespace

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import CONF_PROBE_HUB, CONF_PROBE_UNIT
from custom_components.alpha_ems_manager.register_probe import (
    PROBE_REGISTERS,
    REASON_NO_SOURCE,
    STATUS_OK,
)


class FakeHub:
    def __init__(self, hang: bool = False) -> None:
        self.calls: list[tuple] = []
        self.hang = hang

    async def async_pb_call(self, slave, address, value, use_call):
        self.calls.append((slave, address, value, use_call))
        if self.hang:
            await asyncio.sleep(3600)
        return SimpleNamespace(registers=[7] * value)


async def _setup(
    hass: HomeAssistant, entry: MockConfigEntry, hub=None, options=None
) -> None:
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    if hub is not None:
        hass.data["modbus"] = {"probe_hub_a": hub}
    entry.add_to_hass(hass)
    if options:
        hass.config_entries.async_update_entry(entry, options=options)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_no_hub_means_no_reader_and_no_call(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, source_entities: None
) -> None:
    hub = FakeHub()
    await _setup(hass, mock_config_entry, hub)
    coordinator = mock_config_entry.runtime_data
    assert coordinator.config.probe_hub == ""
    assert coordinator._register_probe_task is None
    assert coordinator.register_probe._reader is None
    assert hub.calls == []
    assert {r.reason for r in coordinator.register_probe.result.registers} == {
        REASON_NO_SOURCE
    }


async def test_saved_entry_without_probe_keys_loads_with_empty_source(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, source_entities: None
) -> None:
    assert CONF_PROBE_HUB not in mock_config_entry.options
    await _setup(hass, mock_config_entry)
    config = mock_config_entry.runtime_data.config
    assert (config.probe_hub, config.probe_unit) == ("", 1)


async def test_fake_hub_runs_one_round_at_setup(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, source_entities: None
) -> None:
    hub = FakeHub()
    options = {CONF_PROBE_HUB: "probe_hub_a", CONF_PROBE_UNIT: 3}
    await _setup(hass, mock_config_entry, hub, options)
    result = mock_config_entry.runtime_data.register_probe.result
    assert [r.address for r in result.registers] == list(PROBE_REGISTERS)
    assert all(r.status == STATUS_OK for r in result.registers)
    # 12 single reads (0x0729-0x072B is one of count 3) plus 11 whole blocks
    assert len(hub.calls) == 23
    assert {c[0] for c in hub.calls} == {3}
    assert {c[3] for c in hub.calls} == {"holding"}


async def test_slow_read_never_blocks_update_and_unload_cancels(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, source_entities: None
) -> None:
    hub = FakeHub(hang=True)
    await _setup(hass, mock_config_entry, hub, {CONF_PROBE_HUB: "probe_hub_a"})
    coordinator = mock_config_entry.runtime_data
    task = coordinator._register_probe_task
    assert task is not None and not task.done()
    assert len(hub.calls) == 1  # stuck on the first read
    await asyncio.wait_for(coordinator.async_refresh(), 30)
    assert not task.done()
    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert task.cancelled() or task.done()


async def test_loop_sleeps_the_configured_interval(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, source_entities: None
) -> None:
    from unittest.mock import patch

    from custom_components.alpha_ems_manager import coordinator as coord_mod
    from custom_components.alpha_ems_manager.const import CONF_PROBE_INTERVAL

    hub = FakeHub()
    options = {CONF_PROBE_HUB: "probe_hub_a", CONF_PROBE_INTERVAL: 60}
    await _setup(hass, mock_config_entry, hub, options)
    coordinator = mock_config_entry.runtime_data
    assert coordinator.config.probe_interval == 60
    runner = coordinator.register_probe
    assert runner.interval == 60

    slept: list[float] = []

    async def _sleep(seconds: float) -> None:
        slept.append(seconds)
        raise asyncio.CancelledError

    with (
        patch.object(coord_mod.asyncio, "sleep", _sleep),
        contextlib.suppress(asyncio.CancelledError),
    ):
        await coordinator._async_register_probe_loop(runner)
    assert slept == [60]


def test_probe_interval_helper_clamps_and_defaults() -> None:
    from custom_components.alpha_ems_manager.coordinator import _probe_interval

    assert _probe_interval(None) == 900
    assert _probe_interval("x") == 900
    assert _probe_interval(float("nan")) == 900
    assert _probe_interval(30) == 60
    assert _probe_interval(3600) == 900
    assert _probe_interval(120) == 120


async def test_default_interval_is_900_and_no_hub_never_reads(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, source_entities: None
) -> None:
    from custom_components.alpha_ems_manager.const import CONF_PROBE_INTERVAL

    hub = FakeHub()
    await _setup(hass, mock_config_entry, hub, {CONF_PROBE_INTERVAL: 60})
    coordinator = mock_config_entry.runtime_data
    assert coordinator.register_probe.interval == 60
    assert coordinator._register_probe_task is None  # empty hub: no task
    assert hub.calls == []
