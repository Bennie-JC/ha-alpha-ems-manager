"""Supplier and preferences steps of the guided wizard."""

from __future__ import annotations

import pytest
import voluptuous as vol
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.helpers import config_validation as cv

from custom_components.alpha_ems_manager.config_flow import steering_for_slider
from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_CAPACITY_KWH,
    CONF_BATTERY_MAX_CHARGE_KW,
    CONF_BATTERY_MAX_DISCHARGE_KW,
    CONF_BATTERY_MIN_SOC_PERCENT,
    CONF_BATTERY_POWER_SIGN,
    CONF_BOILER_COMFORT_C,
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

from .tariff_clock import pinned_2026_clock  # noqa: F401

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
    # The grid meter is detected as a source, so the missing step stays out.
    return InstallationProfile(
        tuple(ProfileItem(c, *values[c], 0.95, "test") for c in categories),
        sources=(("grid_power_entity", "sensor.det_grid"),),
    )


async def _to_supplier(hass, *categories: str, ev_answer: bool | None = None):
    set_profile_provider(lambda _hass: _profile(*categories))
    set_supplier_provider(_catalogue)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    if result["step_id"] == "detected":
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], SAFETY)
    if result["step_id"] == "missing":
        # Answer what the profile lacks; the EV is only present when listed.
        answers = {
            str(k): (
                ("ev" in categories if ev_answer is None else ev_answer)
                if str(k) == "ev_present"
                else 5.0
            )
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
        (
            ("heating",),
            {CONF_BOILER_T_MIN_C, CONF_BOILER_T_MAX_C, CONF_BOILER_COMFORT_C},
        ),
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
    assert len(result["data_schema"].schema) == 6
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


async def test_boiler_max_above_device_max_is_rejected_in_the_wizard(hass) -> None:
    import voluptuous_serialize

    result = await _to_supplier(hass, "heating")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    flow = hass.config_entries.flow._progress[result["flow_id"]]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_BOILER_T_MIN_C: 45, CONF_BOILER_T_MAX_C: 61}
    )
    assert result["step_id"] == "preferences"
    assert result["errors"] == {"base": "boiler_t_max_above_device_max"}
    assert CONF_BOILER_T_MAX_C not in flow._wizard().draft
    voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_BOILER_T_MIN_C: 45, CONF_BOILER_T_MAX_C: 60}
    )
    assert not result.get("errors")
    assert flow._wizard().draft[CONF_BOILER_T_MAX_C] == 60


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


async def test_ev_absent_from_the_profile_is_not_asked(hass) -> None:
    """An undetected EV has a safe default (none): no missing step, no EV fields."""
    result = await _to_supplier(hass, "grid")
    assert result["step_id"] == "supplier"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "summary"


async def test_ev_detected_present_gets_preferences(hass) -> None:
    """A detected EV gets its preference fields without a missing step."""
    result = await _to_supplier(hass, "grid", "ev")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "preferences"
    assert {str(k) for k in result["data_schema"].schema} == {
        CONF_EV_DEPARTURE_TIME,
        CONF_EV_REQUIRED_ENERGY_KWH,
    }


async def test_ev_present_false_in_profile_skips_preferences(hass) -> None:
    """A profile that says there is no EV asks no EV preferences."""
    profile = InstallationProfile(
        (
            ProfileItem("grid", "connection_kw", 10.0, 0.95, "test"),
            ProfileItem("solar", "peak_kw", 5.0, 0.95, "test"),
            ProfileItem("battery", "capacity_kwh", 10.0, 0.95, "test"),
            ProfileItem("ev", "present", False, 0.95, "test"),
        ),
        sources=(("grid_power_entity", "sensor.det_grid"),),
    )
    set_profile_provider(lambda _hass: profile)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], SAFETY)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "preferences"
    assert CONF_EV_DEPARTURE_TIME not in {str(k) for k in result["data_schema"].schema}


async def test_rejected_only_category_gets_no_preferences(hass) -> None:
    """Rejecting the only EV item in the detected step leaves no EV fields."""
    # Recognition asks only uncertain roles, so the EV item is uncertain here.
    profile = _profile("grid", "ev")
    profile = InstallationProfile(
        tuple(
            ProfileItem(i.category, i.key, i.value, 0.3, i.source)
            if i.category == "ev"
            else i
            for i in profile.items
        ),
        sources=profile.sources,
    )
    set_profile_provider(lambda _hass: profile)
    set_supplier_provider(_catalogue)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"wrong_items": ["ev_present"]}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], SAFETY)
    assert result["step_id"] == "missing"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {str(k): 5.0 for k in result["data_schema"].schema if str(k) != "ev_present"}
        | {"ev_present": False},
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "summary"


@pytest.mark.usefixtures("pinned_2026_clock")
async def test_wizard_and_options_economics_store_the_same_keys(
    hass, setup_integration
) -> None:
    """Same supplier answer through the wizard and the supplier options page."""
    from homeassistant.util import dt as dt_util

    from custom_components.alpha_ems_manager.supplier_catalogue import (
        async_supplier_choices,
    )

    from .test_config_flow import open_options

    choice = (await async_supplier_choices(hass, dt_util.now().date()))[0]

    result = await open_options(hass, setup_integration.entry_id, "supplier")
    defaults = {
        str(m): m.default()
        for m in result["data_schema"].schema
        if m.default is not vol.UNDEFINED
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            **defaults,
            CONF_SUPPLIER_ID: choice.supplier_id,
            CONF_CONTRACT_ID: choice.contract_id,
        },
    )
    assert result["step_id"] == "supplier_terms"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"confirm_profile": True}
    )
    # #2349: an upcoming profile adds a second terms page before saving.
    assert result["step_id"] == "supplier_terms_next"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"confirm_profile": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    classic = {k: result["data"][k] for k in (CONF_SUPPLIER_ID, CONF_CONTRACT_ID)}

    set_profile_provider(lambda _hass: _profile("grid"))
    set_supplier_provider(None)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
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
        result["flow_id"], {"supplier_choice": choice.value}
    )
    assert result["step_id"] == "supplier_terms"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"confirm_profile": True}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert {k: result["data"][k] for k in classic} == classic


async def test_supplier_step_dropdown_shows_labels_and_keeps_values(hass) -> None:
    result = await _to_supplier(hass, "grid")
    schema = result["data_schema"].schema
    selector_cfg = next(
        v for k, v in schema.items() if str(k) == "supplier_choice"
    ).config
    assert selector_cfg["options"] == [
        {"value": "acme/dynamic", "label": "Acme - Dynamic"},
        {"value": "acme/fixed", "label": "Acme - Fixed"},
    ]


async def test_options_supplier_dropdowns_show_labels_sorted_by_label(
    hass, setup_integration
) -> None:
    from .test_config_flow import open_options

    result = await open_options(hass, setup_integration.entry_id, "supplier")
    schema = result["data_schema"].schema
    for key in ("supplier_id", "contract_id"):
        options = next(v for k, v in schema.items() if str(k) == key).config["options"]
        assert options
        for option in options:
            assert option["label"]
            assert (
                option["label"]
                == " ".join(
                    option["value"].replace("_", " ").replace("-", " ").split()
                ).title()
            )
        keys = [(o["label"], o["value"]) for o in options]
        assert keys == sorted(keys)


async def test_ev_energy_is_optional_in_the_wizard(hass) -> None:
    """The fallback energy serialises with a suggestion; leaving it out is safe."""
    import voluptuous_serialize
    from homeassistant.helpers.json import json_dumps

    result = await _to_supplier(hass, "grid", "ev")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    energy = next(f for f in fields if f["name"] == CONF_EV_REQUIRED_ENERGY_KWH)
    assert energy["optional"] is True
    assert energy["description"]["suggested_value"] == 10.0
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EV_DEPARTURE_TIME: "07:00:00"}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_EV_REQUIRED_ENERGY_KWH not in result["data"]
    assert result["data"][CONF_EV_DEPARTURE_TIME] == "07:00:00"
