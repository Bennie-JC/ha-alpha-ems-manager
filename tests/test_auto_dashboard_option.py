"""The ``auto_dashboard`` option, its reach into SourceConfig and the lifecycle."""

from __future__ import annotations

from typing import Any

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import async_remove_entry
from custom_components.alpha_ems_manager.const import CONF_AUTO_DASHBOARD, DOMAIN
from custom_components.alpha_ems_manager.coordinator import SourceConfig
from custom_components.alpha_ems_manager.ems_runtime import dashboard_sync as ds


async def test_option_defaults_on_and_reaches_source_config(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    assert setup_integration.runtime_data.config.auto_dashboard is True
    setup_integration.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, CONF_AUTO_DASHBOARD: False},
    )
    assert SourceConfig.from_entry(setup_integration).auto_dashboard is False


async def test_the_control_page_offers_the_option_default_on(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await hass.config_entries.options.async_init(setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "advanced_menu"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "control"}
    )
    defaults: dict[str, Any] = {
        str(k): k.default()
        for k in result["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert defaults[CONF_AUTO_DASHBOARD] is True


async def test_setup_clears_a_stale_dashboard_repair(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, source_entities: None
) -> None:
    from unittest.mock import AsyncMock, patch

    stale = f"dashboard_modified_{mock_config_entry.entry_id}"
    ir.async_create_issue(
        hass,
        DOMAIN,
        stale,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="dashboard_modified",
    )
    mock_config_entry.add_to_hass(hass)
    with patch.object(ds, "async_sync_dashboard", AsyncMock(return_value=None)):
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, stale) is None


async def test_diagnostics_report_the_dashboard_state(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    report = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert report["dashboard"]["state"] in {"managed", "unavailable", "user_modified"}


async def test_entry_removal_removes_the_store_and_keeps_the_dashboard(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    entry_id = setup_integration.entry_id
    backend = _Edited()
    await ds.dashboard_store(hass, entry_id).async_save({"hash": "h", "version": "1"})
    assert await hass.config_entries.async_unload(entry_id)
    await async_remove_entry(hass, setup_integration)
    assert await ds.dashboard_store(hass, entry_id).async_load() is None
    assert backend.live == {"views": []}
    assert backend.saves == []


class _Edited:
    def __init__(self) -> None:
        self.live: dict[str, Any] = {"views": []}
        self.saves: list[dict[str, Any]] = []

    async def async_load(self):
        return self.live

    async def async_save(self, config):
        self.saves.append(config)


async def test_setup_runs_the_dashboard_sync_with_the_option(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, source_entities: None
) -> None:
    from unittest.mock import AsyncMock, patch

    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry,
        options={**mock_config_entry.options, CONF_AUTO_DASHBOARD: False},
    )
    with patch.object(ds, "async_sync_dashboard", AsyncMock()) as sync:
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
    sync.assert_awaited_once()
    assert sync.await_args.kwargs["enabled"] is False
    assert sync.await_args.args[1] == mock_config_entry.entry_id


def _entry(**options: Any) -> MockConfigEntry:
    return MockConfigEntry(domain=DOMAIN, data={}, options=options)


def test_equipment_flags_default_false() -> None:
    config = SourceConfig.from_entry(_entry())
    assert not config.has_boiler
    assert not config.has_heating_cooling
    assert not config.has_outage_management


def test_has_boiler_plan_comes_from_planning_only() -> None:
    assert SourceConfig.from_entry(_entry(boiler_planning_enabled=True)).has_boiler_plan
    for key, value in (
        ("boiler_forecast_enabled", True),
        ("boiler_device", "water_heater.boiler"),
    ):
        config = SourceConfig.from_entry(_entry(**{key: value}))
        assert config.has_boiler is True
        assert config.has_boiler_plan is False


@pytest.mark.parametrize(
    "key", ["boiler_planning_enabled", "boiler_forecast_enabled", "boiler_device"]
)
def test_has_boiler_from_each_source(key: str) -> None:
    value: Any = "water_heater.boiler" if key == "boiler_device" else True
    assert SourceConfig.from_entry(_entry(**{key: value})).has_boiler is True
    assert SourceConfig.from_entry(_entry(**{key: False})).has_boiler is False


@pytest.mark.parametrize("key", ["airco_planning_enabled", "airco_device"])
def test_has_heating_cooling_from_each_source(key: str) -> None:
    value: Any = "climate.airco" if key == "airco_device" else True
    config = SourceConfig.from_entry(_entry(**{key: value}))
    assert config.has_heating_cooling is True
    assert config.has_boiler is False
    assert SourceConfig.from_entry(_entry(**{key: False})).has_heating_cooling is False


def test_has_outage_management_from_reserve_or_detection_source() -> None:
    reserve = SourceConfig.from_entry(_entry(emergency_reserve_enabled=True))
    assert reserve.has_outage_management is True
    mode = SourceConfig.from_entry(
        _entry(outage_detect_inverter_work_mode="select.inverter_mode")
    )
    assert mode.has_outage_management is True
    assert (
        SourceConfig.from_entry(
            _entry(emergency_reserve_enabled=False)
        ).has_outage_management
        is False
    )


def test_outage_detection_source_in_entry_data_counts() -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"outage_detect_inverter_work_mode": "select.inverter_mode"},
        options={},
    )
    assert SourceConfig.from_entry(entry).has_outage_management is True


async def test_run_sync_stores_no_card_for_a_device_with_only_dead_entities(
    hass: HomeAssistant,
) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, patch

    hass.states.async_set("sensor.acme_dead", "unavailable")
    hass.states.async_set("sensor.acme_off", "unknown")
    hass.states.async_set("sensor.acme_live", "4")
    results = {
        k: SimpleNamespace(
            name=n,
            area=None,
            function="other",
            confidence="base",
            card_entity_ids=ids,
        )
        for k, n, ids in (
            ("a", "Dead socket", ("sensor.acme_dead", "sensor.acme_off")),
            ("b", "Mixed socket", ("sensor.acme_dead", "sensor.acme_live")),
        )
    }
    entry = SimpleNamespace(
        entry_id="e1",
        runtime_data=SimpleNamespace(
            config=SimpleNamespace(
                auto_dashboard=True,
                has_pv=False,
                battery_soc_entity=None,
                ev_power_entity=None,
                has_heating_cooling=False,
                has_boiler=False,
                has_boiler_plan=False,
                boiler_temperature_entity="",
                has_outage_management=False,
            ),
            device_functions=results,
        ),
    )
    with patch.object(ds, "async_sync_dashboard", AsyncMock()) as sync:
        await ds.async_run_dashboard_sync(hass, entry)
    devices = sync.await_args.kwargs["profile"].devices
    assert [(d.name, d.entity_ids) for d in devices] == [
        ("Dead socket", ()),
        ("Mixed socket", ("sensor.acme_live",)),
    ]


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ({}, 0.02),
        ({"min_charge_net_benefit_eur": 0.0}, 0.0),
        ({"min_charge_net_benefit_eur": 0.31}, 0.31),
        ({"min_charge_net_benefit_eur": None}, 0.02),
    ],
)
def test_min_charge_net_benefit_from_entry(options, expected) -> None:
    config = SourceConfig.from_entry(_entry(**options))
    assert config.min_charge_net_benefit_eur == expected
