"""Option-gated sensors: orphan registry entries go, wanted ones stay (#2059, #2060)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_AIRCO_PLANNING_ENABLED,
    CONF_BOILER_PLANNING_ENABLED,
    CONF_DEVICE_ROLES,
    CONF_EMERGENCY_RESERVE_ENABLED,
    CONF_EV_CHARGER_ENTITY,
    CONF_EV_PLANNING_ENABLED,
    DOMAIN,
)
from custom_components.alpha_ems_manager.entity_cleanup import (
    remove_sensor_registry_entries,
)
from custom_components.alpha_ems_manager.sensor import (
    EMERGENCY_RESERVE_SENSORS,
    EXPECTATION_BOILER_SENSOR,
    EXPECTATION_HEATING_COOLING_SENSOR,
    _expectation_descriptions,
    _option_gated_sensor_keys,
)

from . import upgrade_fixtures as uf

START_ADVICE = "ng_start_advice_time"
COP_TREND = "forecast_error_trend_cop"
RETIRED_NEXT_CHANGE = "emergency_next_change"


def _entry(hass, mock_config_entry, **options) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=mock_config_entry.title,
        data=mock_config_entry.data,
        options={**mock_config_entry.options, **options},
        version=mock_config_entry.version,
    )
    entry.add_to_hass(hass)
    return entry


def _unique_ids(hass, entry) -> set[str]:
    return {
        row.unique_id
        for row in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }


async def _setup(hass, entry) -> None:
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_orphans_are_removed_without_options(
    hass, mock_config_entry, source_entities
) -> None:
    entry = _entry(hass, mock_config_entry, **{CONF_AIRCO_PLANNING_ENABLED: False})
    uf.register_sensor(hass, entry, START_ADVICE)
    uf.register_sensor(hass, entry, COP_TREND)
    await _setup(hass, entry)
    ids = _unique_ids(hass, entry)
    assert f"{entry.entry_id}_{START_ADVICE}" not in ids
    assert f"{entry.entry_id}_{COP_TREND}" not in ids


async def test_wanted_entries_are_kept_with_options(
    hass, mock_config_entry, source_entities
) -> None:
    entry = _entry(
        hass,
        mock_config_entry,
        **{
            CONF_AIRCO_PLANNING_ENABLED: True,
            CONF_DEVICE_ROLES: {"sensor.washer_energy": "deferrable"},
        },
    )
    await _setup(hass, entry)
    ids = _unique_ids(hass, entry)
    assert f"{entry.entry_id}_{START_ADVICE}" in ids
    assert f"{entry.entry_id}_{COP_TREND}" in ids


async def test_cleanup_leaves_other_entries_alone(hass, mock_config_entry) -> None:
    entry = _entry(hass, mock_config_entry)
    other = _entry(hass, mock_config_entry)
    uf.register_sensor(hass, entry, "short")
    uf.register_sensor(hass, entry, "very_short")
    uf.register_sensor(hass, other, "short")
    remove_sensor_registry_entries(hass, entry, ("short",))
    assert _unique_ids(hass, entry) == {f"{entry.entry_id}_very_short"}
    assert _unique_ids(hass, other) == {f"{other.entry_id}_short"}


@pytest.mark.parametrize("keys", [(), frozenset()])
async def test_empty_keys_remove_nothing(hass, mock_config_entry, keys) -> None:
    entry = _entry(hass, mock_config_entry)
    uf.register_sensor(hass, entry, "short")
    remove_sensor_registry_entries(hass, entry, keys)
    assert _unique_ids(hass, entry) == {f"{entry.entry_id}_short"}


@pytest.mark.parametrize("enabled", [False, True], ids=["reserve_off", "reserve_on"])
async def test_reserve_sensor_entries_follow_the_option(
    hass, mock_config_entry, source_entities, enabled
) -> None:
    """Off: orphans go. On (raised or not, decided at setup): they stay."""
    entry = _entry(hass, mock_config_entry, **{CONF_EMERGENCY_RESERVE_ENABLED: enabled})
    for description in EMERGENCY_RESERVE_SENSORS:
        uf.register_sensor(hass, entry, description.key)
    await _setup(hass, entry)
    ids = _unique_ids(hass, entry)
    for description in EMERGENCY_RESERVE_SENSORS:
        assert (f"{entry.entry_id}_{description.key}" in ids) is enabled


@pytest.mark.parametrize("enabled", [False, True], ids=["reserve_off", "reserve_on"])
async def test_retired_next_change_entry_is_removed_silently(
    hass, mock_config_entry, source_entities, enabled
) -> None:
    """The merged next-change sensor goes at setup, whatever the reserve option."""
    entry = _entry(hass, mock_config_entry, **{CONF_EMERGENCY_RESERVE_ENABLED: enabled})
    uf.register_sensor(hass, entry, RETIRED_NEXT_CHANGE)
    await _setup(hass, entry)
    assert f"{entry.entry_id}_{RETIRED_NEXT_CHANGE}" not in _unique_ids(hass, entry)
    assert not [i for (_, i) in ir.async_get(hass).issues if "next_change" in i]


async def test_cleanup_ignores_other_platforms_and_domains(
    hass, mock_config_entry
) -> None:
    entry = _entry(hass, mock_config_entry)
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "binary_sensor", DOMAIN, f"{entry.entry_id}_short", config_entry=entry
    )
    registry.async_get_or_create(
        "sensor", "other_platform", f"{entry.entry_id}_short", config_entry=entry
    )
    remove_sensor_registry_entries(hass, entry, ("short",))
    assert len(er.async_entries_for_config_entry(registry, entry.entry_id)) == 2


_EXPECTATION_CASES = [
    (CONF_BOILER_PLANNING_ENABLED, EXPECTATION_BOILER_SENSOR),
    (CONF_AIRCO_PLANNING_ENABLED, EXPECTATION_HEATING_COOLING_SENSOR),
]


@pytest.mark.parametrize("enabled", [False, True], ids=["option_off", "option_on"])
@pytest.mark.parametrize(
    ("option", "description"), _EXPECTATION_CASES, ids=["boiler", "airco"]
)
async def test_expectation_sensor_entries_follow_the_option(
    hass, mock_config_entry, source_entities, option, description, enabled
) -> None:
    entry = _entry(hass, mock_config_entry, **{option: enabled})
    uf.register_sensor(hass, entry, description.key)
    await _setup(hass, entry)
    assert (f"{entry.entry_id}_{description.key}" in _unique_ids(hass, entry)) is (
        enabled
    )
    # No notice is raised for the cleanup itself (other issues may exist).
    assert not [
        issue_id
        for _, issue_id in ir.async_get(hass).issues
        if description.key in issue_id
    ]


def test_gated_set_covers_every_conditional_expectation_sensor() -> None:
    """A sensor `_expectation_descriptions` adds only conditionally must be gated."""
    options = {
        CONF_BOILER_PLANNING_ENABLED: True,
        CONF_AIRCO_PLANNING_ENABLED: True,
        CONF_EV_PLANNING_ENABLED: True,
        CONF_EV_CHARGER_ENTITY: "sensor.charger",
    }
    always = {d.key for d in _expectation_descriptions({}, SimpleNamespace())}
    everything = _expectation_descriptions(options, SimpleNamespace(ev_configured=True))
    conditional = {d.key for d in everything} - always
    assert {
        EXPECTATION_BOILER_SENSOR.key,
        EXPECTATION_HEATING_COOLING_SENSOR.key,
    } <= conditional
    assert conditional <= _option_gated_sensor_keys()
    assert always.isdisjoint(_option_gated_sensor_keys())


TARIFFS_UPDATED = "ng_tariffs_updated"


@pytest.mark.parametrize(
    ("possible", "kept"),
    [(False, False), (True, True), (None, True)],
    ids=["false_drops", "true_keeps", "unset_keeps"],
)
async def test_tariffs_updated_sensor_follows_the_auto_confirm_answer(
    hass, mock_config_entry, source_entities, possible, kept
) -> None:
    """The answer is stored before the platform forward; the registry follows it."""
    from unittest.mock import patch

    entry = _entry(hass, mock_config_entry)
    uf.register_sensor(hass, entry, TARIFFS_UPDATED)

    async def _answer(hass_, entry_, registry) -> bool:
        entry_.runtime_data.tariff_auto_confirm_possible = possible
        return False

    with patch(
        "custom_components.alpha_ems_manager.ems_runtime.tariff_auto_confirm"
        ".async_auto_confirm",
        _answer,
    ):
        await _setup(hass, entry)
    assert (f"{entry.entry_id}_{TARIFFS_UPDATED}" in _unique_ids(hass, entry)) is kept
    assert not [i for (_, i) in ir.async_get(hass).issues if "tariffs_updated" in i]


async def test_tariffs_updated_sensor_created_when_the_answer_comes_after(
    hass, mock_config_entry, source_entities
) -> None:
    """Sensor setup before any answer exists (nothing stored): the sensor stays."""
    from unittest.mock import AsyncMock, patch

    entry = _entry(hass, mock_config_entry)
    with patch(
        "custom_components.alpha_ems_manager.ems_runtime.tariff_auto_confirm"
        ".async_auto_confirm",
        AsyncMock(return_value=False),
    ):
        await _setup(hass, entry)
    assert entry.runtime_data.tariff_auto_confirm_possible is None
    assert f"{entry.entry_id}_{TARIFFS_UPDATED}" in _unique_ids(hass, entry)
