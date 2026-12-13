"""Supplier and preferences steps of the guided wizard."""

from __future__ import annotations

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType, InvalidData

from custom_components.alpha_ems_manager.config_flow import steering_for_slider
from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_CAPACITY_KWH,
    CONF_BATTERY_MAX_CHARGE_KW,
    CONF_BATTERY_MAX_DISCHARGE_KW,
    CONF_BATTERY_MIN_SOC_PERCENT,
    CONF_BATTERY_POWER_SIGN,
    CONF_BOILER_T_MAX_C,
    CONF_BOILER_T_MIN_C,
    CONF_CONTRACT_ID,
    CONF_EV_DEPARTURE_TIME,
    CONF_EV_REQUIRED_ENERGY_KWH,
    CONF_GRID_POWER_SIGN,
    CONF_STEERING,
    CONF_SUPPLIER_ID,
    DOMAIN,
    SIGN_BATTERY_NEGATIVE_IS_CHARGE,
    SIGN_GRID_POSITIVE_IS_IMPORT,
    STEERING_ALPHAESS_OWN,
    STEERING_EMS_LP,
)
from custom_components.alpha_ems_manager.setup_profile import (
    InstallationProfile,
    ProfileItem,
    set_profile_provider,
)
from custom_components.alpha_ems_manager.supplier_catalogue import (
    SupplierChoice,
    set_supplier_provider,
)

SAFETY = {
    CONF_BATTERY_CAPACITY_KWH: 10.0,
    CONF_BATTERY_MAX_CHARGE_KW: 5.0,
    CONF_BATTERY_MAX_DISCHARGE_KW: 5.0,
    "grid_connection_kw": 17.0,
    CONF_BATTERY_MIN_SOC_PERCENT: 20.0,
    CONF_BATTERY_POWER_SIGN: SIGN_BATTERY_NEGATIVE_IS_CHARGE,
    CONF_GRID_POWER_SIGN: SIGN_GRID_POSITIVE_IS_IMPORT,
}


@pytest.fixture(autouse=True)
def _restore():
    yield
    set_profile_provider(None)
    set_supplier_provider(None)


def _profile(*categories: str) -> InstallationProfile:
    values = {
        "grid": ("connection_kw", 10.0),
        "solar": ("peak_kw", 5.0),
        "battery": ("capacity_kwh", 10.0),
        "ev": ("present", True),
        "heating": ("boiler_present", True),
    }
    return InstallationProfile(
        tuple(ProfileItem(c, *values[c], 0.95, "test") for c in categories)
    )


async def _to_supplier(hass, *categories: str):
    set_profile_provider(lambda _hass: _profile(*categories))
    set_supplier_provider(_catalogue)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"classic_setup": False}
    )
    if result["step_id"] == "detected":
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], SAFETY)
    if result["step_id"] == "missing":
        # Answer what the profile lacks; the EV is only present when listed.
        answers = {
            str(k): ("ev" in categories if str(k) == "ev_present" else 5.0)
            for k in result["data_schema"].schema
        }
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], answers
        )
    return result


async def _catalogue(hass, today):
    return (SupplierChoice("acme", "dynamic"), SupplierChoice("acme", "fixed"))


async def test_supplier_step_stores_the_economics_keys(hass) -> None:
    result = await _to_supplier(hass, "grid", "battery")
    assert result["step_id"] == "supplier"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"supplier_choice": "acme/fixed"}
    )
    assert result["step_id"] == "preferences"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"savings_vs_comfort": 80}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_SUPPLIER_ID] == "acme"
    assert result["data"][CONF_CONTRACT_ID] == "fixed"


async def test_supplier_left_empty_stores_nothing(hass) -> None:
    result = await _to_supplier(hass, "grid")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    # No battery, EV or heating: the preferences step is skipped.
    assert result["step_id"] == "summary"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert CONF_SUPPLIER_ID not in result["data"]
    assert CONF_CONTRACT_ID not in result["data"]


async def test_unknown_supplier_is_rejected_and_stores_nothing(hass) -> None:
    result = await _to_supplier(hass, "grid")
    flow = hass.config_entries.flow._progress[result["flow_id"]]
    with pytest.raises(InvalidData):
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {"supplier_choice": "nobody/none"}
        )
    assert CONF_SUPPLIER_ID not in flow._wizard().draft


async def test_default_provider_lists_registry_pairs(hass) -> None:
    from datetime import date

    from custom_components.alpha_ems_manager.supplier_catalogue import (
        async_supplier_choices,
    )

    choices = await async_supplier_choices(hass, date(2026, 12, 13))
    assert choices
    assert all(c.supplier_id and c.contract_id for c in choices)


@pytest.mark.parametrize(
    ("categories", "expected"),
    [
        (("grid",), None),
        (("battery",), {"savings_vs_comfort"}),
        (("heating",), {CONF_BOILER_T_MIN_C, CONF_BOILER_T_MAX_C}),
        (("ev",), {CONF_EV_DEPARTURE_TIME, CONF_EV_REQUIRED_ENERGY_KWH}),
    ],
)
async def test_preference_fields_only_for_present_equipment(
    hass, categories, expected
) -> None:
    result = await _to_supplier(hass, *categories)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    if expected is None:
        assert result["step_id"] == "summary"
        return
    assert result["step_id"] == "preferences"
    assert {str(k) for k in result["data_schema"].schema} == expected


async def test_all_categories_show_all_fields_and_store_mapped_keys(hass) -> None:
    result = await _to_supplier(hass, "battery", "ev", "heating")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert len(result["data_schema"].schema) == 5
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "savings_vs_comfort": 20,
            CONF_BOILER_T_MIN_C: 50,
            CONF_BOILER_T_MAX_C: 60,
            CONF_EV_DEPARTURE_TIME: "06:30:00",
            CONF_EV_REQUIRED_ENERGY_KWH: 25.0,
        },
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    data = result["data"]
    assert data[CONF_STEERING] == STEERING_ALPHAESS_OWN
    assert "savings_vs_comfort" not in data
    assert data[CONF_BOILER_T_MIN_C] == 50
    assert data[CONF_BOILER_T_MAX_C] == 60
    assert data[CONF_EV_DEPARTURE_TIME] == "06:30:00"
    assert data[CONF_EV_REQUIRED_ENERGY_KWH] == 25.0


async def test_boiler_min_above_max_is_rejected(hass) -> None:
    result = await _to_supplier(hass, "heating")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    flow = hass.config_entries.flow._progress[result["flow_id"]]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_BOILER_T_MIN_C: 70, CONF_BOILER_T_MAX_C: 50}
    )
    assert result["step_id"] == "preferences"
    assert result["errors"] == {"base": "boiler_t_min_above_t_max"}
    assert CONF_BOILER_T_MIN_C not in flow._wizard().draft


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, STEERING_ALPHAESS_OWN),
        (49, STEERING_ALPHAESS_OWN),
        (50, STEERING_EMS_LP),
        (100, STEERING_EMS_LP),
    ],
)
def test_slider_maps_to_steering(value, expected) -> None:
    assert steering_for_slider(value) == expected


async def test_wizard_entry_matches_classic_economics_and_steering_keys(hass) -> None:
    """The wizard stores the same keys and values as the options economics page."""
    from homeassistant.util import dt as dt_util

    from custom_components.alpha_ems_manager.config_flow import (
        _economics_schema,
        _validate_supplier,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.registry import profile_at
    from custom_components.alpha_ems_manager.ems_runtime.registry_notice import (
        async_load_registry,
    )

    registry = await async_load_registry(hass)
    today = dt_util.now().date()
    profile = next(
        p
        for p in registry.profiles
        if profile_at(registry, p.supplier_id, p.contract_id, today)
    )
    classic = {
        CONF_SUPPLIER_ID: profile.supplier_id,
        CONF_CONTRACT_ID: profile.contract_id,
    }
    assert _validate_supplier(registry, classic, today) == {}
    assert {CONF_SUPPLIER_ID, CONF_CONTRACT_ID} <= {
        str(k) for k in _economics_schema(lambda k, d=None: d, registry).schema
    }
    set_profile_provider(lambda _hass: _profile("grid"))
    set_supplier_provider(None)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"classic_setup": False}
    )
    if result["step_id"] == "detected":
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], SAFETY)
    if result["step_id"] == "missing":
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                str(k): (False if str(k) == "ev_present" else 5.0)
                for k in result["data_schema"].schema
            },
        )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"supplier_choice": f"{profile.supplier_id}/{profile.contract_id}"},
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    for key, value in classic.items():
        assert result["data"][key] == value
