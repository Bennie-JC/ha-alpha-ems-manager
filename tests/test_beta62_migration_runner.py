"""Config entry 2.5 -> 2.6 runner: backup marker, key mapping, idempotence."""

from __future__ import annotations

from unittest.mock import patch

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import (
    _migrate_2_5_to_2_6,
    async_migrate_entry,
    migration,
)
from custom_components.alpha_ems_manager.const import (
    CONFIG_ENTRY_MINOR_VERSION,
    DOMAIN,
)

DATA = {"name": "Home", "house_load_entity": "sensor.load"}


INVERTER = {
    "inverter_ac_max_kw": 10.0,
    "inverter_model": "SMILE-G3-T10",
    "boiler_comfort_c": 52.5,  # 2.18 step: derived from the default band
}
PERMITS_OFF = {"ev_control_stage": "shadow"} | dict.fromkeys(
    (
        "permit_battery",
        "permit_ev",
        "permit_boiler",
        "permit_airco",
        "permit_pv_curtail",
    ),
    False,
)


def _entry(hass, *, minor=5, options=None):
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=minor,
        data=dict(DATA),
        options=dict(options or {}),
    )
    entry.add_to_hass(hass)
    return entry


def test_apply_mapping_target_written_before_source_removed() -> None:
    new, dropped = migration.apply_mapping({"old": 1, "keep": 2}, {"old": "new"})
    assert new == {"new": 1, "keep": 2}
    assert dropped == [{"key": "old", "value": 1, "target": "new"}]


def test_apply_mapping_never_overwrites_existing_target() -> None:
    new, _ = migration.apply_mapping({"old": 1, "new": 9}, {"old": "new"})
    assert new == {"new": 9}


def test_apply_mapping_none_drops_and_is_idempotent() -> None:
    first, dropped = migration.apply_mapping({"old": 1}, {"old": None})
    assert first == {}
    assert dropped == [{"key": "old", "value": 1, "target": None}]
    second, again = migration.apply_mapping(first, {"old": None})
    assert second == first and again == []


def test_default_mapping_is_the_extension_point() -> None:
    assert migration.KEY_MAPPING == {}


async def test_2_5_loads_to_2_6_with_marker(hass: HomeAssistant) -> None:
    entry = _entry(hass, options={"a": 1, "ev_label": "Car"})
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert dict(entry.data) == DATA
    marker = entry.options["migration_backup"]
    assert marker["source_minor_version"] == 5
    assert marker["timestamp"]
    assert marker["dropped"] == [
        {"key": "ev_label", "value": "Car", "target": "_retired_options"}
    ]
    assert entry.options["a"] == 1


async def test_step_twice_keeps_options_and_one_marker(hass: HomeAssistant) -> None:
    entry = _entry(hass, options={"ev_label": "Car"})
    _migrate_2_5_to_2_6(hass, entry)
    snapshot = dict(entry.options)
    _migrate_2_5_to_2_6(hass, entry)
    assert dict(entry.options) == snapshot
    assert list(entry.options).count("migration_backup") == 1


async def test_mapping_target_and_none_recorded_in_marker(hass: HomeAssistant) -> None:
    entry = _entry(hass, options={"old": 1, "gone": 2, "keep": 3})
    with patch.dict(migration.KEY_MAPPING, {"old": "new", "gone": None}):
        assert await async_migrate_entry(hass, entry) is True
    assert entry.options["new"] == 1
    assert "old" not in entry.options and "gone" not in entry.options
    assert entry.options["keep"] == 3
    assert entry.options["migration_backup"]["dropped"] == [
        {"key": "old", "value": 1, "target": "new"},
        {"key": "gone", "value": 2, "target": None},
    ]


async def test_2_8_entry_gains_only_value_origin(hass: HomeAssistant) -> None:
    entry = _entry(hass, minor=8, options={"ev_label": "Car"})
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert dict(entry.options) == {
        "ev_label": "Car",
        "value_origin": {},
        **PERMITS_OFF,
        **INVERTER,
    }


async def test_newer_minor_version_is_left_untouched(hass: HomeAssistant) -> None:
    entry = _entry(hass, minor=99, options={"a": 1})
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == 99
    assert dict(entry.options) == {"a": 1}


async def test_existing_backup_is_not_rewritten_and_values_serialise(
    hass: HomeAssistant,
) -> None:
    import json

    old = {"source_minor_version": 5, "timestamp": "t", "dropped": []}
    entry = _entry(hass, options={"ev_label": "Car", "migration_backup": old})
    _migrate_2_5_to_2_6(hass, entry)
    assert entry.options["migration_backup"] == old
    fresh = _entry(hass, options={"ev_label": {"a": [1, "x"]}})
    _migrate_2_5_to_2_6(hass, fresh)
    json.dumps(fresh.options["migration_backup"])


async def test_retired_step_adds_values_to_an_existing_marker(
    hass: HomeAssistant,
) -> None:
    from custom_components.alpha_ems_manager import _migrate_2_6_to_2_7

    marker = {"source_minor_version": 5, "timestamp": "t", "dropped": []}
    entry = _entry(
        hass,
        minor=6,
        options={"boiler_control_confirmed": True, "migration_backup": marker},
    )
    _migrate_2_6_to_2_7(hass, entry)
    assert entry.options["migration_backup"]["dropped"] == [
        {
            "key": "boiler_control_confirmed",
            "value": True,
            "target": "_retired_options",
        }
    ]


def _profile_patches(suggestions=None, error=None):
    target = (
        "custom_components.alpha_ems_manager.option_suggestions.suggest_source_options"
    )
    if error is not None:
        return patch(target, side_effect=error)
    return patch(target, return_value=suggestions)


async def test_2_7_fills_missing_sources_and_keeps_stored_options(
    hass: HomeAssistant,
) -> None:
    stored = {"a": 1, "grid_power_entity": None}
    entry = _entry(hass, minor=7, options=dict(stored))
    with _profile_patches({"solar_power_entity": "sensor.pv"}) as spy:
        assert await async_migrate_entry(hass, entry) is True
    assert spy.call_args.args[1] == stored
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert dict(entry.data) == DATA
    assert entry.options["solar_power_entity"] == "sensor.pv"
    assert entry.options["a"] == 1
    assert entry.options["grid_power_entity"] is None
    assert entry.options["migration_backup"]["filled"] == {
        "solar_power_entity": "sensor.pv"
    }
    assert not any("confirm" in key for key in entry.options if key != "a")


async def test_2_7_discovery_failure_keeps_options_and_bumps(
    hass: HomeAssistant,
) -> None:
    entry = _entry(hass, minor=7, options={"a": 1})
    with _profile_patches(error=RuntimeError("boom")):
        assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert dict(entry.options) == {
        "a": 1,
        "value_origin": {},
        **PERMITS_OFF,
        **INVERTER,
    }


async def test_2_7_nothing_discovered_adds_no_marker(hass: HomeAssistant) -> None:
    entry = _entry(hass, minor=7, options={"a": 1})
    with _profile_patches({}):
        assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert dict(entry.options) == {
        "a": 1,
        "value_origin": {},
        **PERMITS_OFF,
        **INVERTER,
    }
