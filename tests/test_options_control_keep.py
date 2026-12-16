"""Boiler, airco and control pages keep stored optional entities when a field is absent.

The frontend omits an emptied field, so absence never means "clear". An entity or
time field clears only through its ``clear_<key>`` checkbox, the airco device list
only through an explicitly submitted empty list, and ``REDACTED`` never
overwrites. Synthetic ids only.
"""

from __future__ import annotations

from typing import Any

import pytest
import voluptuous as vol
from homeassistant.components.diagnostics import REDACTED
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.config_flow import (
    _AIRCO_OPTIONAL_ENTITY_KEYS,
)
from custom_components.alpha_ems_manager.const import (
    CONF_AIRCO_DEVICES,
    CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY,
    CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY,
    CONF_BOILER_TEMPERATURE_ENTITY,
    CONF_SCHEDULE_CHARGE_START,
    CONF_SCHEDULE_CHARGE_STOP,
    CONF_SCHEDULE_DISCHARGE_START,
    CONF_SCHEDULE_DISCHARGE_STOP,
    CONF_WEATHER_ENTITY,
    CONF_WEATHER_FALLBACK_ENTITY,
)

from .test_config_flow import open_options

#: The audited intersection of each page's schema with the optional entity keys.
PAGE_OPTIONAL_KEYS: dict[str, tuple[str, ...]] = {
    "boiler": (CONF_BOILER_TEMPERATURE_ENTITY,),
    "airco": (
        CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY,
        CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY,
        CONF_WEATHER_ENTITY,
        CONF_WEATHER_FALLBACK_ENTITY,
    ),
    "control_mode": (CONF_AIRCO_DEVICES,),
    "control": (
        CONF_SCHEDULE_CHARGE_START,
        CONF_SCHEDULE_CHARGE_STOP,
        CONF_SCHEDULE_DISCHARGE_START,
        CONF_SCHEDULE_DISCHARGE_STOP,
    ),
    "control_targets": (),
}

STORED: dict[str, Any] = {
    CONF_BOILER_TEMPERATURE_ENTITY: "sensor.test_boiler_temp",
    CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY: "sensor.test_outdoor",
    CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY: "sensor.test_indoor",
    CONF_WEATHER_ENTITY: "weather.test_primary",
    CONF_WEATHER_FALLBACK_ENTITY: "weather.test_fallback",
    CONF_AIRCO_DEVICES: ["climate.test_a"],
    CONF_SCHEDULE_CHARGE_START: "01:00:00",
    CONF_SCHEDULE_CHARGE_STOP: "03:00:00",
    CONF_SCHEDULE_DISCHARGE_START: "17:00:00",
    CONF_SCHEDULE_DISCHARGE_STOP: "20:00:00",
}
CHECKBOX_KEYS = tuple(k for k in STORED if k != CONF_AIRCO_DEVICES)
PAGES = tuple(PAGE_OPTIONAL_KEYS)

pytestmark = pytest.mark.usefixtures("full_profile")


async def _open(hass: HomeAssistant, entry: MockConfigEntry, page: str) -> dict:
    if page in ("boiler", "airco"):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        return await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": page}
        )
    return await open_options(hass, entry.entry_id, page)


def _seed(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    hass.config_entries.async_update_entry(entry, options={**entry.options, **STORED})


async def _submit(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    page: str,
    drop: tuple[str, ...] = (),
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Open ``page``, submit its defaults without ``drop`` plus ``extra``."""
    form = await _open(hass, entry, page)
    assert form["type"] is FlowResultType.FORM
    data = {
        str(k): k.default()
        for k in form["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    for key in drop:
        data.pop(key, None)
    data.update(extra or {})
    result = await hass.config_entries.options.async_configure(form["flow_id"], data)
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    return dict(result["data"])


async def test_page_intersection_with_optional_keys_is_pinned(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A new optional key on a page must be added to the table above."""
    for page, expected in PAGE_OPTIONAL_KEYS.items():
        form = await _open(hass, setup_integration, page)
        keys = {str(k) for k in form["data_schema"].schema}
        found = tuple(k for k in _AIRCO_OPTIONAL_ENTITY_KEYS if k in keys)
        assert set(found) == set(expected), page
        clears = {k for k in keys if k.startswith("clear_")}
        assert clears == {f"clear_{k}" for k in expected if k != CONF_AIRCO_DEVICES}, (
            page
        )


@pytest.mark.parametrize("page", PAGES)
async def test_absent_optional_keys_are_kept(
    hass: HomeAssistant, setup_integration: MockConfigEntry, page: str
) -> None:
    _seed(hass, setup_integration)
    optional = PAGE_OPTIONAL_KEYS[page]
    data = await _submit(hass, setup_integration, page, drop=optional)
    for key in optional:
        assert data[key] == STORED[key]
    for key, value in STORED.items():
        assert data[key] == value


async def test_weather_entities_kept_when_absent_on_airco(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _seed(hass, setup_integration)
    data = await _submit(
        hass,
        setup_integration,
        "airco",
        drop=(CONF_WEATHER_ENTITY, CONF_WEATHER_FALLBACK_ENTITY),
    )
    assert data[CONF_WEATHER_ENTITY] == "weather.test_primary"
    assert data[CONF_WEATHER_FALLBACK_ENTITY] == "weather.test_fallback"


@pytest.mark.parametrize(
    ("page", "key"),
    [
        (p, k)
        for p, keys in PAGE_OPTIONAL_KEYS.items()
        for k in keys
        if k in CHECKBOX_KEYS
    ],
)
async def test_checkbox_clears_only_the_ticked_key(
    hass: HomeAssistant, setup_integration: MockConfigEntry, page: str, key: str
) -> None:
    _seed(hass, setup_integration)
    optional = PAGE_OPTIONAL_KEYS[page]
    data = await _submit(
        hass, setup_integration, page, drop=optional, extra={f"clear_{key}": True}
    )
    assert key not in data
    assert not any(k.startswith("clear_") for k in data)
    for other in optional:
        if other != key:
            assert data[other] == STORED[other]


async def test_airco_devices_clear_only_with_explicit_empty_list(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _seed(hass, setup_integration)
    kept = await _submit(
        hass, setup_integration, "control_mode", drop=(CONF_AIRCO_DEVICES,)
    )
    assert kept[CONF_AIRCO_DEVICES] == ["climate.test_a"]
    cleared = await _submit(
        hass,
        setup_integration,
        "control_mode",
        drop=(CONF_AIRCO_DEVICES,),
        extra={CONF_AIRCO_DEVICES: []},
    )
    assert cleared[CONF_AIRCO_DEVICES] == []


@pytest.mark.parametrize("page", [p for p in PAGES if PAGE_OPTIONAL_KEYS[p]])
async def test_redacted_never_overwrites(
    hass: HomeAssistant, setup_integration: MockConfigEntry, page: str
) -> None:
    """The form schemas reject the marker, so drive the merge on the flow itself."""
    _seed(hass, setup_integration)
    form = await _open(hass, setup_integration, page)
    flow = hass.config_entries.options._progress[form["flow_id"]]
    optional = PAGE_OPTIONAL_KEYS[page]
    value = [REDACTED] if page == "control_mode" else REDACTED
    result = flow._save_merged(dict.fromkeys(optional, value), form["data_schema"])
    for key in optional:
        assert result["data"][key] == STORED[key]
