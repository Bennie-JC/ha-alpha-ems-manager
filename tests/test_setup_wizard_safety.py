"""Safety-critical confirmation step of the guided wizard."""

from __future__ import annotations

import pytest
import voluptuous as vol
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_CAPACITY_KWH,
    CONF_BATTERY_MAX_CHARGE_KW,
    CONF_BATTERY_MAX_DISCHARGE_KW,
    CONF_BATTERY_MIN_SOC_PERCENT,
    CONF_BATTERY_POWER_SIGN,
    CONF_GRID_POWER_SIGN,
    DOMAIN,
    SIGN_BATTERY_NEGATIVE_IS_CHARGE,
    SIGN_GRID_POSITIVE_IS_IMPORT,
)
from custom_components.alpha_ems_manager.setup_profile import (
    InstallationProfile,
    ProfileItem,
    set_profile_provider,
    stub_profile,
)

GOOD = {
    CONF_BATTERY_CAPACITY_KWH: 10.0,
    CONF_BATTERY_MAX_CHARGE_KW: 5.0,
    CONF_BATTERY_MAX_DISCHARGE_KW: 5.0,
    "grid_connection_kw": 17.0,
    CONF_BATTERY_MIN_SOC_PERCENT: 20.0,
    CONF_BATTERY_POWER_SIGN: SIGN_BATTERY_NEGATIVE_IS_CHARGE,
    CONF_GRID_POWER_SIGN: SIGN_GRID_POSITIVE_IS_IMPORT,
}


@pytest.fixture(autouse=True)
def _restore_provider():
    yield
    set_profile_provider(None)


def _profile(confidence: float) -> InstallationProfile:
    return InstallationProfile(
        tuple(
            ProfileItem(i.category, i.key, i.value, confidence, "test")
            for i in stub_profile().items
        ),
        sources=stub_profile().sources,
    )


async def _to_safety(hass: HomeAssistant, profile: InstallationProfile | None = None):
    set_profile_provider(lambda _hass: profile or _profile(0.95))
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    if result["step_id"] == "detected":
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    return result


def _suggested(result, key):
    for marker in result["data_schema"].schema:
        if marker == key:
            return (marker.description or {}).get("suggested_value")
    raise KeyError(key)


async def test_safety_shown_even_when_all_items_have_high_confidence(hass) -> None:
    result = await _to_safety(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "safety"
    assert _suggested(result, CONF_BATTERY_CAPACITY_KWH) == 10.0
    assert _suggested(result, "grid_connection_kw") == 10.0


async def test_safety_shown_with_empty_profile(hass) -> None:
    result = await _to_safety(hass, InstallationProfile(()))
    assert result["step_id"] == "safety"


async def test_no_default_for_limits_the_profile_does_not_give(hass) -> None:
    result = await _to_safety(hass)
    assert _suggested(result, CONF_BATTERY_MAX_CHARGE_KW) is None
    assert _suggested(result, CONF_BATTERY_MAX_DISCHARGE_KW) is None
    for marker in result["data_schema"].schema:
        if marker in (CONF_BATTERY_MAX_CHARGE_KW, CONF_BATTERY_MAX_DISCHARGE_KW):
            assert marker.default is vol.UNDEFINED


@pytest.mark.parametrize(
    ("field", "value"),
    [
        (CONF_BATTERY_CAPACITY_KWH, 0.0),
        (CONF_BATTERY_CAPACITY_KWH, 5000.0),
        (CONF_BATTERY_MAX_CHARGE_KW, 0.0),
        (CONF_BATTERY_MAX_DISCHARGE_KW, 500.0),
        ("grid_connection_kw", 0.0),
        ("grid_connection_kw", 1000.0),
        (CONF_BATTERY_MIN_SOC_PERCENT, 100.0),
        (CONF_BATTERY_POWER_SIGN, "sideways"),
        (CONF_GRID_POWER_SIGN, "sideways"),
    ],
)
async def test_bad_value_gives_field_error(hass, field, value) -> None:
    from custom_components.alpha_ems_manager import config_flow

    assert field in config_flow._validate_safety({**GOOD, field: value})
    assert config_flow._validate_safety(GOOD) == {}


async def test_form_error_keeps_user_on_step_and_stores_nothing(hass) -> None:
    result = await _to_safety(hass)
    flow = hass.config_entries.flow._progress[result["flow_id"]]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**GOOD, CONF_BATTERY_MIN_SOC_PERCENT: 100.0}
    )
    assert result["step_id"] == "safety"
    assert CONF_BATTERY_MIN_SOC_PERCENT in result["errors"]
    assert CONF_BATTERY_MIN_SOC_PERCENT not in flow._wizard().draft


async def test_confirmed_values_create_entry_with_flat_keys(hass) -> None:
    result = await _to_safety(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], GOOD)
    while result["step_id"] in ("supplier", "preferences"):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "summary"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    for key, value in GOOD.items():
        assert result["data"][key] == value


async def test_missing_step_does_not_ask_confirmed_safety_items(hass) -> None:
    profile = InstallationProfile(
        tuple(i for i in _profile(0.95).items if i.key != "capacity_kwh"),
        sources=stub_profile().sources,
    )
    result = await _to_safety(hass, profile)
    assert _suggested(result, CONF_BATTERY_CAPACITY_KWH) is None
    result = await hass.config_entries.flow.async_configure(result["flow_id"], GOOD)
    # Capacity was entered in the safety step, so missing has nothing left.
    while result["step_id"] in ("supplier", "preferences"):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "summary"
