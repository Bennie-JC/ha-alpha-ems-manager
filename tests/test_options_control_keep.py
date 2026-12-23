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
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.config_flow import (
    _AIRCO_OPTIONAL_ENTITY_KEYS,
)
from custom_components.alpha_ems_manager.const import (
    CONF_AIRCO_DEVICES,
    CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY,
    CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY,
    CONF_BATTERY_EXPECTED_LIFE_CYCLES,
    CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
    CONF_BATTERY_WARRANTY_CYCLES,
    CONF_BOILER_ENERGY_ENTITY,
    CONF_BOILER_POWER_ENTITY,
    CONF_BOILER_TEMPERATURE_ENTITY,
    CONF_EMERGENCY_WINTER_END_MONTH,
    CONF_EMERGENCY_WINTER_START_MONTH,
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
    "boiler": (
        CONF_BOILER_TEMPERATURE_ENTITY,
        CONF_BOILER_ENERGY_ENTITY,
        CONF_BOILER_POWER_ENTITY,
    ),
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
    CONF_BOILER_ENERGY_ENTITY: "sensor.test_boiler_kwh",
    CONF_BOILER_POWER_ENTITY: "sensor.test_boiler_w",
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


#: Numeric fields (no ``clear_<key>`` checkbox) per page: the winter window of
#: the emergency step, the wear floor on advanced and the warranty cycles on
#: economics. The values are synthetic and differ from every default, so a
#: reset to the default would show.
NUMERIC_KEPT_KEYS: dict[str, dict[str, Any]] = {
    "emergency": {
        CONF_EMERGENCY_WINTER_START_MONTH: 11,
        CONF_EMERGENCY_WINTER_END_MONTH: 3,
    },
    "advanced": {CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 0.037},
    "economics": {
        CONF_BATTERY_WARRANTY_CYCLES: 7321,
        CONF_BATTERY_EXPECTED_LIFE_CYCLES: 8123,
    },
}
#: Keys that are optional in the schema (absent is valid); the months are required.
NUMERIC_OPTIONAL_KEYS: dict[str, tuple[str, ...]] = {
    "advanced": (CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,),
    "economics": (CONF_BATTERY_WARRANTY_CYCLES, CONF_BATTERY_EXPECTED_LIFE_CYCLES),
}
NUMERIC_PAGES = tuple(NUMERIC_KEPT_KEYS)
_NUMERIC_CASES = [(p, k) for p, keys in NUMERIC_KEPT_KEYS.items() for k in keys]
_OPTIONAL_CASES = [(p, k) for p, keys in NUMERIC_OPTIONAL_KEYS.items() for k in keys]


def _seed_numeric(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    stored = {k: v for keys in NUMERIC_KEPT_KEYS.values() for k, v in keys.items()}
    hass.config_entries.async_update_entry(entry, options={**entry.options, **stored})


@pytest.mark.parametrize("page", NUMERIC_PAGES)
async def test_numeric_keys_are_kept_when_absent(
    hass: HomeAssistant, setup_integration: MockConfigEntry, page: str
) -> None:
    """Every key is absent from the submission, the stored value survives."""
    _seed_numeric(hass, setup_integration)
    keys = tuple(NUMERIC_KEPT_KEYS[page])
    data = await _submit(hass, setup_integration, page, drop=keys)
    # Also the keys of the other pages survive this unrelated save.
    for stored in NUMERIC_KEPT_KEYS.values():
        for key, value in stored.items():
            assert data[key] == value


@pytest.mark.parametrize(
    ("page", "key", "odd"),
    [
        ("economics", CONF_BATTERY_WARRANTY_CYCLES, 0.5),
        ("economics", CONF_BATTERY_WARRANTY_CYCLES, "abc"),
        ("economics", CONF_BATTERY_WARRANTY_CYCLES, 10**9),
        ("advanced", CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH, "x"),
        ("advanced", CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH, 5.0),
    ],
)
async def test_odd_stored_value_save_keeps_every_other_key(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    page: str,
    key: str,
    odd: Any,
) -> None:
    """A stale value is not suggested, the save passes and other keys survive."""
    _seed_numeric(hass, setup_integration)
    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, key: odd}
    )
    data = await _submit(hass, setup_integration, page)
    for stored in NUMERIC_KEPT_KEYS.values():
        for other, value in stored.items():
            if other != key:
                assert data[other] == value, other


@pytest.mark.parametrize(("page", "key"), _NUMERIC_CASES)
async def test_numeric_key_submitted_value_replaces_stored(
    hass: HomeAssistant, setup_integration: MockConfigEntry, page: str, key: str
) -> None:
    _seed_numeric(hass, setup_integration)
    new = NUMERIC_KEPT_KEYS[page][key] - 1 if page != "advanced" else 0.021
    data = await _submit(hass, setup_integration, page, extra={key: new})
    assert data[key] == new


@pytest.mark.parametrize(("page", "key"), _OPTIONAL_CASES)
async def test_numeric_key_clears_only_itself_on_explicit_empty(
    hass: HomeAssistant, setup_integration: MockConfigEntry, page: str, key: str
) -> None:
    """No clear checkbox, and the selector rejects ``""`` (the frontend omits an
    emptied field), so the clear path is the merge of an explicit empty value."""
    _seed_numeric(hass, setup_integration)
    form = await _open(hass, setup_integration, page)
    assert f"clear_{key}" not in {str(k) for k in form["data_schema"].schema}
    flow = hass.config_entries.options._progress[form["flow_id"]]
    data = flow._merge_page({key: ""}, form["data_schema"])
    assert key not in data
    for stored in NUMERIC_KEPT_KEYS.values():
        for other, value in stored.items():
            if other != key:
                assert data[other] == value, other


@pytest.mark.parametrize(("page", "key"), _OPTIONAL_CASES)
async def test_numeric_key_never_stores_the_redaction_marker(
    hass: HomeAssistant, setup_integration: MockConfigEntry, page: str, key: str
) -> None:
    _seed_numeric(hass, setup_integration)
    form = await _open(hass, setup_integration, page)
    flow = hass.config_entries.options._progress[form["flow_id"]]
    data = flow._merge_page({key: REDACTED}, form["data_schema"])
    assert data[key] == NUMERIC_KEPT_KEYS[page][key]


@pytest.mark.parametrize("key", tuple(NUMERIC_KEPT_KEYS["emergency"]))
async def test_winter_month_rejects_the_redaction_marker(
    hass: HomeAssistant, setup_integration: MockConfigEntry, key: str
) -> None:
    _seed_numeric(hass, setup_integration)
    form = await _open(hass, setup_integration, "emergency")
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            form["flow_id"], {key: REDACTED}
        )
    assert setup_integration.options[key] == NUMERIC_KEPT_KEYS["emergency"][key]
