"""Tests for the discovery-based option suggestions."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_CAPACITY_KWH,
    CONF_BATTERY_MAX_CHARGE_KW,
    CONF_BATTERY_MAX_DISCHARGE_KW,
)
from custom_components.alpha_ems_manager.ems.discovery.confidence import (
    Confidence,
    Source,
    discovered,
)
from custom_components.alpha_ems_manager.ems.discovery.profile import (
    BatteryInfo,
    InstallationProfile,
)
from custom_components.alpha_ems_manager.option_suggestions import (
    suggest_battery_options,
)

from .test_config_flow import open_options

SRC = Source("test", "battery.synthetic")


def _d(value: float, conf: Confidence = Confidence.CERTAIN, **kw: Any):
    return discovered(value, conf, SRC, **kw)


def _profile(*batteries: BatteryInfo) -> InstallationProfile:
    return InstallationProfile(batteries=batteries)


FULL = BatteryInfo(
    ref="b1",
    capacity_kwh_net=_d(10.0),
    max_charge_kw=_d(5.0),
    max_discharge_kw=_d(4.0),
)


def test_full_profile_is_suggested() -> None:
    assert suggest_battery_options(_profile(FULL), {}, {}) == {
        CONF_BATTERY_CAPACITY_KWH: 10.0,
        CONF_BATTERY_MAX_CHARGE_KW: 5.0,
        CONF_BATTERY_MAX_DISCHARGE_KW: 4.0,
    }


def test_partial_profile_suggests_only_found_values() -> None:
    battery = BatteryInfo(ref="b1", capacity_kwh_net=_d(7.0))
    assert suggest_battery_options(_profile(battery), {}, {}) == {
        CONF_BATTERY_CAPACITY_KWH: 7.0
    }


def test_nothing_found_gives_nothing() -> None:
    assert suggest_battery_options(InstallationProfile(), {}, {}) == {}
    assert suggest_battery_options(None, {}, {}) == {}


def test_stored_values_and_explicit_none_win() -> None:
    result = suggest_battery_options(
        _profile(FULL),
        {CONF_BATTERY_CAPACITY_KWH: None},
        {CONF_BATTERY_MAX_CHARGE_KW: 3.0},
    )
    assert result == {CONF_BATTERY_MAX_DISCHARGE_KW: 4.0}


def test_only_auto_accepted_values_are_suggested() -> None:
    battery = BatteryInfo(
        ref="b1",
        capacity_kwh_net=_d(10.0, needs_confirmation=True),
        max_charge_kw=_d(5.0, Confidence.LIKELY, safety_critical=True),
        max_discharge_kw=_d(4.0, Confidence.LIKELY),
    )
    assert suggest_battery_options(_profile(battery), {}, {}) == {
        CONF_BATTERY_MAX_DISCHARGE_KW: 4.0
    }


def test_several_batteries_are_summed_only_when_all_report() -> None:
    second = BatteryInfo(ref="b2", capacity_kwh_net=_d(5.0))
    assert suggest_battery_options(_profile(FULL, second), {}, {}) == {
        CONF_BATTERY_CAPACITY_KWH: 15.0
    }


CLASSIFY = "custom_components.alpha_ems_manager.ems.discovery.classify.run_classifiers"


def _never_stored(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Drop the hardware keys the shared fixture stores, as on an upgraded install."""
    keys = (
        CONF_BATTERY_CAPACITY_KWH,
        CONF_BATTERY_MAX_CHARGE_KW,
        CONF_BATTERY_MAX_DISCHARGE_KW,
    )
    hass.config_entries.async_update_entry(
        entry,
        data={k: v for k, v in entry.data.items() if k not in keys},
        options={k: v for k, v in entry.options.items() if k not in keys},
    )


def _fields(result: dict[str, Any]) -> dict[str, Any]:
    return {
        str(m): (m.description or {}).get("suggested_value")
        for m in result["data_schema"].schema
    }


async def test_form_shows_suggestions_and_writes_nothing(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    entry = setup_integration
    _never_stored(hass, entry)
    before = dict(entry.options)
    with patch(CLASSIFY, return_value=_profile(FULL)):
        result = await open_options(hass, entry.entry_id, "battery")
    fields = _fields(result)
    assert fields[CONF_BATTERY_CAPACITY_KWH] == 10.0
    assert fields[CONF_BATTERY_MAX_CHARGE_KW] == 5.0
    assert fields[CONF_BATTERY_MAX_DISCHARGE_KW] == 4.0
    assert dict(entry.options) == before


async def test_stored_none_is_not_overridden_in_the_form(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    entry = setup_integration
    _never_stored(hass, entry)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_BATTERY_CAPACITY_KWH: None}
    )
    with patch(CLASSIFY, return_value=_profile(FULL)):
        result = await open_options(hass, entry.entry_id, "battery")
    fields = _fields(result)
    assert fields[CONF_BATTERY_CAPACITY_KWH] is None
    assert fields[CONF_BATTERY_MAX_CHARGE_KW] == 5.0


async def test_discovery_failure_renders_form_without_suggestions(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _never_stored(hass, setup_integration)
    with patch(CLASSIFY, side_effect=RuntimeError("boom")):
        result = await open_options(hass, setup_integration.entry_id, "battery")
    assert result["type"] is FlowResultType.FORM
    fields = _fields(result)
    assert fields[CONF_BATTERY_CAPACITY_KWH] is None
    assert fields[CONF_BATTERY_MAX_CHARGE_KW] is None


async def test_stored_value_in_entry_data_beats_the_suggestion(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _never_stored(hass, setup_integration)
    hass.config_entries.async_update_entry(
        setup_integration,
        data={**setup_integration.data, CONF_BATTERY_MAX_CHARGE_KW: 3.0},
    )
    with patch(CLASSIFY, return_value=_profile(FULL)):
        result = await open_options(hass, setup_integration.entry_id, "battery")
    assert _fields(result)[CONF_BATTERY_MAX_CHARGE_KW] == 3.0
