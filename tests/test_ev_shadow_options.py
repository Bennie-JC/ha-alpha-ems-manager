"""EV shadow options UI: stage and parked SoC age on the EV step, and the card."""

from __future__ import annotations

import json
from typing import Any

import pytest
import voluptuous_serialize
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.json import json_dumps
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.dashboard.generator import build_dashboard
from custom_components.alpha_ems_manager.dashboard.profile_stub import (
    InstallationProfile,
)
from custom_components.alpha_ems_manager.ems.ev.const import CONF_EV_STATE_ENTITY

STAGE = const.CONF_EV_CONTROL_STAGE
AGE = const.CONF_EV_SOC_MAX_AGE_MIN
COST = const.SENSOR_EV_EXPECTED_COST


async def _open_ev(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry_id)
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "ev"}
    )


def _serialised(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    return {f["name"]: f for f in fields}


async def test_fields_exist_serialise_and_defaults_round_trip(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _open_ev(hass, setup_integration.entry_id)
    fields = _serialised(result)
    assert fields[STAGE]["default"] == "shadow"
    assert fields[STAGE]["selector"]["select"]["options"] == ["shadow", "live"]
    assert fields[AGE]["default"] == 1440.0
    submit = {n: f["default"] for n, f in fields.items() if "default" in f}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], submit
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[STAGE] == "shadow"
    assert setup_integration.options[AGE] == 1440.0


async def test_values_are_stored_and_state_entity_is_kept(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, CONF_EV_STATE_ENTITY: "sensor.plug"},
    )
    result = await _open_ev(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {STAGE: "live", AGE: 90}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[STAGE] == "live"
    assert setup_integration.options[AGE] == 90
    assert setup_integration.options[CONF_EV_STATE_ENTITY] == "sensor.plug"


@pytest.mark.parametrize(
    "stored",
    [
        {STAGE: None, AGE: None},
        {STAGE: "bogus", AGE: "x"},
        {STAGE: 5, AGE: -3},
        {STAGE: "live", AGE: 10**9},
        {STAGE: "live", AGE: True},
    ],
)
async def test_stored_none_or_stale_values_serialise_and_submit(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    result = await _open_ev(hass, setup_integration.entry_id)
    fields = _serialised(result)
    expected_stage = stored[STAGE] if stored[STAGE] == "live" else "shadow"
    assert fields[STAGE]["default"] == expected_stage
    assert fields[AGE]["default"] == 1440.0
    submit = {n: f["default"] for n, f in fields.items() if "default" in f}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], submit
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[STAGE] == expected_stage
    assert setup_integration.options[AGE] == 1440.0


def _cost_cards(profile: InstallationProfile) -> list[Any]:
    config = build_dashboard(profile, lambda key: f"sensor.x_{key}")
    return [
        c
        for c in json.dumps(config["views"]).split('"type"')
        if "ev_expected_cost" in c
    ]


def test_cost_card_only_when_ev_planning_is_on() -> None:
    assert _cost_cards(InstallationProfile(has_ev=True, ev_planning=True))
    assert not _cost_cards(InstallationProfile(has_ev=True, ev_planning=False))
    assert not _cost_cards(InstallationProfile(has_ev=False, ev_planning=True))
    assert COST == "ev_expected_cost"


def test_cost_card_titles_exist_in_en_and_nl() -> None:
    from custom_components.alpha_ems_manager.dashboard import titles

    for language in ("en", "nl"):
        lookup = titles.title_lookup(language)
        assert lookup("card_ev_expected_cost") != "card_ev_expected_cost"


STOP = "ev_charge_stop_time"


async def test_stop_time_field_defaults_to_0230_and_round_trips(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _open_ev(hass, setup_integration.entry_id)
    fields = _serialised(result)
    assert fields[STOP]["description"]["suggested_value"] == "02:30"
    assert "clear_" + STOP in fields
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {STOP: "03:15:00"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[STOP] == "03:15:00"


@pytest.mark.parametrize("stored", ["01:45:00", None, "junk"])
async def test_stop_time_stored_values_serialise_and_clear_switches_off(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: Any
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, STOP: stored}
    )
    result = await _open_ev(hass, setup_integration.entry_id)
    fields = _serialised(result)
    assert fields[STOP]["description"]["suggested_value"] == stored
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"clear_" + STOP: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    # An explicit None (not a removed key) so the 02:30 default does not return.
    assert STOP in setup_integration.options
    assert setup_integration.options[STOP] is None
