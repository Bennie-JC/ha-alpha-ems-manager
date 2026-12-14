"""Wizard router, injected profile stub and guided flow skeleton."""

from __future__ import annotations

import dataclasses

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.setup_profile import (
    CATEGORIES,
    STUB_SOURCE,
    STUB_VALUES,
    InstallationProfile,
    ProfileItem,
    get_profile,
    set_profile_provider,
    stub_profile,
)
from custom_components.alpha_ems_manager.setup_wizard import (
    STEP_ORDER,
    next_step,
    remaining_steps,
)


@pytest.fixture(autouse=True)
def _restore_provider():
    yield
    set_profile_provider(None)


def test_router_orders_steps_and_skips_nothing_to_ask() -> None:
    assert remaining_steps(set()) == ["welcome", "summary"]
    assert remaining_steps({"supplier", "detected"}) == [
        "welcome",
        "detected",
        "supplier",
        "summary",
    ]
    assert remaining_steps(set(STEP_ORDER)) == list(STEP_ORDER)


def test_next_step_follows_remaining_and_ends_on_summary() -> None:
    remaining = remaining_steps({"safety"})
    assert next_step(remaining, "welcome") == "safety"
    assert next_step(remaining, "safety") == "summary"
    assert next_step(remaining, "summary") == "summary"
    # A step that is not in the list still moves on to the next one that is.
    assert next_step(remaining, "detected") == "safety"


def test_stub_is_synthetic_and_has_the_agreed_fields() -> None:
    profile = stub_profile()
    assert profile.items
    for item in profile.items:
        assert item.source == "stub" == STUB_SOURCE
        assert item.value in STUB_VALUES
        assert item.category in CATEGORIES
        assert 0.0 <= item.confidence <= 1.0
    assert {f.name for f in dataclasses.fields(ProfileItem)} == {
        "category",
        "key",
        "value",
        "confidence",
        "source",
        "safety_critical",
        "origin",
    }
    with pytest.raises(dataclasses.FrozenInstanceError):
        profile.items = ()  # type: ignore[misc]


def test_profile_item_validates_input() -> None:
    with pytest.raises(ValueError, match=r"unknown profile category|between 0 and 1"):
        ProfileItem("nope", "k", 1.0, 0.5, "x")
    with pytest.raises(ValueError, match=r"unknown profile category|between 0 and 1"):
        ProfileItem("grid", "k", 1.0, 1.5, "x")


async def test_get_profile_uses_the_injected_provider(hass: HomeAssistant) -> None:
    assert get_profile(hass) == stub_profile()
    custom = InstallationProfile((ProfileItem("grid", "k", 1.0, 1.0, "test"),))
    set_profile_provider(lambda _hass: custom)
    assert get_profile(hass) is custom


async def test_guided_flow_creates_an_entry_from_stub_data(
    hass: HomeAssistant,
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "welcome"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "detected"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "safety"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "battery_capacity_kwh": 10.0,
            "battery_max_charge_kw": 5.0,
            "battery_max_discharge_kw": 5.0,
            "grid_connection_kw": 10.0,
            "battery_min_soc_percent": 20.0,
            "battery_power_sign": "negative_is_charge",
            "grid_power_sign": "positive_is_import",
        },
    )
    assert result["type"] is FlowResultType.FORM
    while result["step_id"] in ("supplier", "preferences"):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "summary"
    assert "grid" in result["description_placeholders"]["detected"]

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
