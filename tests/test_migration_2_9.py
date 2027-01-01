"""Config entry 2.8 -> 2.9: add-only ``value_origin`` mapping."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import _migrate_2_8_to_2_9, async_migrate_entry
from custom_components.alpha_ems_manager.const import (
    CONFIG_ENTRY_MINOR_VERSION,
    DOMAIN,
)

# The 2.8 -> 2.9 step also defaults the EV shadow gate to "shadow" (#3522).
PERMITS_OFF = {
    "ev_control_stage": "shadow",
    "permit_battery": False,
    "permit_ev": False,
    "permit_boiler": False,
    "permit_airco": False,
    "permit_pv_curtail": False,
}

OPTIONS = {"a": 1, "nested": {"x": [1, 2]}, "unknown_future_key": "keep"}


def _entry(hass, *, minor=8, options=None):
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=minor,
        data={"name": "Home"},
        options=dict(OPTIONS if options is None else options),
    )
    entry.add_to_hass(hass)
    return entry


INVERTER_OPTIONS = {
    "inverter_ac_max_kw": 10.0,
    "inverter_model": "SMILE-G3-T10",
    "boiler_comfort_c": 52.5,  # minor 18: derived from the default band
}


async def test_minor_8_gains_empty_value_origin(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION == 18
    assert dict(entry.options) == {
        **OPTIONS,
        "value_origin": {},
        **PERMITS_OFF,
        **INVERTER_OPTIONS,
    }
    assert dict(entry.data) == {"name": "Home"}


async def test_step_twice_changes_nothing(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    _migrate_2_8_to_2_9(hass, entry)
    first = dict(entry.options)
    _migrate_2_8_to_2_9(hass, entry)
    assert dict(entry.options) == first
    assert await async_migrate_entry(hass, entry) is True
    assert dict(entry.options) == {**first, **INVERTER_OPTIONS}


async def test_existing_value_origin_is_kept(hass: HomeAssistant) -> None:
    entry = _entry(hass, options={"value_origin": {"k": "user"}})
    assert await async_migrate_entry(hass, entry) is True
    assert dict(entry.options) == {
        "value_origin": {"k": "user"},
        **PERMITS_OFF,
        **INVERTER_OPTIONS,
    }


async def test_minor_99_is_untouched(hass: HomeAssistant) -> None:
    entry = _entry(hass, minor=99)
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == 99
    assert dict(entry.options) == OPTIONS


async def test_retired_sensor_removed_for_this_entry_only(
    hass: HomeAssistant, monkeypatch
) -> None:
    from homeassistant.helpers import entity_registry as er

    import custom_components.alpha_ems_manager as mod

    monkeypatch.setattr(mod, "_RETIRED_SENSOR_KEYS_2_9", ("gone_key",))
    entry = _entry(hass)
    other = _entry(hass)
    registry = er.async_get(hass)
    mine = registry.async_get_or_create(
        "sensor", DOMAIN, f"{entry.entry_id}_gone_key", config_entry=entry
    )
    kept_key = registry.async_get_or_create(
        "sensor", DOMAIN, f"{entry.entry_id}_stays", config_entry=entry
    )
    theirs = registry.async_get_or_create(
        "sensor", DOMAIN, f"{other.entry_id}_gone_key", config_entry=other
    )
    assert await async_migrate_entry(hass, entry) is True
    assert registry.async_get(mine.entity_id) is None
    assert registry.async_get(kept_key.entity_id) is not None
    assert registry.async_get(theirs.entity_id) is not None


async def test_retired_option_dropped_and_recorded_once(
    hass: HomeAssistant, monkeypatch
) -> None:
    import custom_components.alpha_ems_manager as mod

    monkeypatch.setattr(mod, "_RETIRED_OPTION_KEYS_2_9", ("old_opt",))
    entry = _entry(hass, options={**OPTIONS, "old_opt": 42})
    assert await async_migrate_entry(hass, entry) is True
    options = dict(entry.options)
    assert "old_opt" not in options
    assert options["value_origin"] == {}
    marker = options["migration_backup"]
    assert marker["source_minor_version"] == 8
    assert marker["dropped"] == [{"key": "old_opt", "value": 42, "target": None}]
    first = dict(options)
    mod._migrate_2_8_to_2_9(hass, entry)
    assert dict(entry.options) == first


async def test_retired_option_appends_to_existing_marker_without_duplicate(
    hass: HomeAssistant, monkeypatch
) -> None:
    import custom_components.alpha_ems_manager as mod

    monkeypatch.setattr(mod, "_RETIRED_OPTION_KEYS_2_9", ("old_opt",))
    marker = {
        "source_minor_version": 5,
        "timestamp": "t0",
        "dropped": [{"key": "old_opt", "value": 1, "target": None}],
    }
    entry = _entry(
        hass,
        options={
            "old_opt": 2,
            "value_origin": {"k": "user"},
            "migration_backup": marker,
        },
    )
    mod._migrate_2_8_to_2_9(hass, entry)
    assert dict(entry.options) == {
        "value_origin": {"k": "user"},
        "migration_backup": marker,
        **PERMITS_OFF,
    }


async def test_backup_and_ups_keys_are_dropped_and_recorded_once(
    hass: HomeAssistant,
) -> None:
    old = {
        "emergency_has_backup": True,
        "emergency_backup_max_kw": 5.0,
        "outage_detect_ups_bypass": "sensor.synthetic_ups",
    }
    entry = _entry(hass, options={**OPTIONS, **old})
    assert await async_migrate_entry(hass, entry) is True
    options = dict(entry.options)
    assert not set(old) & set(options)
    dropped = {d["key"]: d["value"] for d in options["migration_backup"]["dropped"]}
    assert dropped == old
    assert len(options["migration_backup"]["dropped"]) == 3
    assert options["unknown_future_key"] == "keep"
