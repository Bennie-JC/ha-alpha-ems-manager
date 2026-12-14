"""Upgrade from beta.63: migrate, set up, first cycle, assert the service calls.

An invented beta.63 entry (minor 8, old per-device execution flags on, mode still
``shadow``, outage automatic control off) is migrated and set up next to fake
devices. The first cycle must not write to any device and outage automatic control
must stay OFF. The migrated options then drive the real write paths once with the
mode switched to ``active``, which shows what the old flags became.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import (
    airco_write,
    async_migrate_entry,
    boiler_write,
    easee_write,
)
from custom_components.alpha_ems_manager.const import (
    CONFIG_ENTRY_MINOR_VERSION,
    CONFIG_ENTRY_VERSION,
    DOMAIN,
)
from tests.ems.matrix.test_actuation_matrix import Rig
from tests.fakes import FakeAirco, FakeBoiler, FakeEvCharger
from tests.fixtures.beta63_seed import (
    AIRCO,
    BETA63_DATA,
    BETA63_MINOR_VERSION,
    BETA63_OPTIONS,
    BOILER,
    ENTRY_ID,
)

NOW = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)


def _entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Test Home",
        entry_id=ENTRY_ID,
        data={
            **BETA63_DATA,
            "house_load_entity": "sensor.test_house_load",
            "battery_soc_entity": "sensor.test_battery_soc",
            "battery_power_entity": "sensor.test_battery_power",
            "pv_power_entity": "sensor.test_pv_power",
            "grid_power_entity": "sensor.test_grid_power",
        },
        options=dict(BETA63_OPTIONS),
        version=CONFIG_ENTRY_VERSION,
        minor_version=BETA63_MINOR_VERSION,
    )


def _fakes(hass: HomeAssistant) -> tuple[FakeBoiler, FakeAirco, FakeEvCharger]:
    return (
        FakeBoiler(hass, BOILER),
        FakeAirco(hass, AIRCO),
        FakeEvCharger(hass),
    )


@pytest.mark.slow
async def test_beta63_upgrade_first_cycle_writes_nothing(
    hass: HomeAssistant, source_entities
) -> None:
    fakes = _fakes(hass)
    entry = _entry()
    entry.add_to_hass(hass)

    assert await async_migrate_entry(hass, entry) is True
    assert (entry.version, entry.minor_version) == (2, CONFIG_ENTRY_MINOR_VERSION)
    # The old flags became permits.
    for permit in ("permit_ev", "permit_boiler", "permit_airco"):
        assert entry.options[permit] is True
    assert entry.options["outage_automatic_control"] is False

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED

    # The first cycle ran inside setup: no device received a service call.
    for fake in fakes:
        assert fake.calls == []
    # The stored ``shadow`` mode is never ``active``: it reads as ``trial``.
    assert entry.options["control_mode"] in ("shadow", "trial")
    assert entry.options["outage_automatic_control"] is False


async def test_beta63_migrated_options_write_once_in_active(
    hass: HomeAssistant, monkeypatch
) -> None:
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.const.BOILER_CONTROL_EXECUTION_AVAILABLE",
        True,
    )
    monkeypatch.setattr(airco_write.const, "AIRCO_CONTROL_EXECUTION_AVAILABLE", True)
    monkeypatch.setattr(easee_write, "EV_CONTROL_EXECUTION_AVAILABLE", True)
    rig = Rig(hass)
    entry = _entry()
    entry.add_to_hass(hass)
    assert await async_migrate_entry(hass, entry) is True
    options = {
        **entry.options,
        "boiler_device": rig.boiler.entity_id,
        "airco_device": rig.airco.entity_id,
        "airco_devices": [rig.airco.entity_id],
    }

    async def read_limit():
        return (6.0, 6.0, 6.0)

    from custom_components.alpha_ems_manager.ems.execution.airco import AircoIntent
    from custom_components.alpha_ems_manager.ems.execution.ev import EvIntent
    from custom_components.alpha_ems_manager.ems.execution.ownership import Decision

    for mode, expected in (("trial", 0), ("active", 1)):
        results = [
            await boiler_write.async_write_boiler_setpoint(
                hass,
                58.0,
                options,
                control_mode=mode,
                ownership=Decision.WRITE,
                state=boiler_write.BoilerWriteState(),
                now=NOW,
                base_c=45.0,
            ),
            await airco_write.async_write_airco_setpoint(
                hass,
                AircoIntent("heat", 1.0, NOW),
                options,
                control_mode=mode,
                ownership=Decision.WRITE,
                state=airco_write.AircoWriteState(),
                now=NOW,
                base_c=21.0,
            ),
            await easee_write.async_write_ev_limit(
                hass,
                EvIntent(True, 4140.0, 6.0, NOW),
                options,
                control_mode=mode,
                state=easee_write.EvWriteState(),
                read_limit=read_limit,
                now=NOW,
            ),
        ]
        assert [len(f.calls) for f in rig.devices().values()] == [expected] * 3
        assert all((r.status == "written") is bool(expected) for r in results)
    assert entry.options["outage_automatic_control"] is False
