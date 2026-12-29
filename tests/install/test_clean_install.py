"""Clean-install proof: the config entry loads in a venv with manifest deps only."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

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
from custom_components.alpha_ems_manager.ems.discovery.classify import run_classifiers
from custom_components.alpha_ems_manager.ems.tariffs.registry import load_bundled
from custom_components.alpha_ems_manager.option_suggestions import (
    detected_source_entities,
)
from custom_components.alpha_ems_manager.setup_profile import set_profile_provider
from custom_components.alpha_ems_manager.supplier_catalogue import (
    SupplierChoice,
    set_supplier_provider,
)
from tests.ems.discovery.scenarios import ALL_SCENARIOS

#: A fixed moment halfway a quarter, far from the quarter tick.
MID_QUARTER = datetime(2030, 1, 7, 10, 7, 30, tzinfo=UTC)

READER = "custom_components.alpha_ems_manager.ems.discovery.reader.read_snapshot"
FIXTURES = ("alphaess_standard", "alphaess_extended")

#: The only values a person types: the safety limits and sign conventions.
SAFETY = {
    CONF_BATTERY_CAPACITY_KWH: 10.0,
    CONF_BATTERY_MAX_CHARGE_KW: 5.0,
    CONF_BATTERY_MAX_DISCHARGE_KW: 5.0,
    "grid_connection_kw": 10.0,
    CONF_BATTERY_MIN_SOC_PERCENT: 20.0,
    CONF_BATTERY_POWER_SIGN: SIGN_BATTERY_NEGATIVE_IS_CHARGE,
    CONF_GRID_POWER_SIGN: SIGN_GRID_POSITIVE_IS_IMPORT,
}


async def test_entry_loads_without_errors(
    hass: HomeAssistant,
    source_entities,
    mock_config_entry: MockConfigEntry,
    caplog,
    freezer,
) -> None:
    # A fixed clock in the middle of a quarter: on the wall clock a quarter tick
    # (second 5 of minute 0/15/30/45) could fire during setup and add a third
    # no_prices skip, which is logged at ERROR by design.
    freezer.move_to(MID_QUARTER)
    mock_config_entry.add_to_hass(hass)
    with caplog.at_level(logging.DEBUG):
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.LOADED
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert not errors, [r.getMessage() for r in errors]


@pytest.mark.parametrize("name", FIXTURES)
async def test_new_install_needs_only_safety_supplier_and_contract(
    hass: HomeAssistant, name: str
) -> None:
    """The wizard over a synthetic install asks nothing else and keeps every source."""
    snapshot = ALL_SCENARIOS[name]().snapshot
    detected = detected_source_entities(run_classifiers(snapshot))
    assert detected, "the fixture must expose sources to detect"

    registry = load_bundled()
    today = dt_util.now().date()
    pick = next(
        p
        for p in registry.profiles
        if p.valid_from <= today and (p.valid_to is None or today < p.valid_to)
    )
    choice = SupplierChoice(pick.supplier_id, pick.contract_id)

    async def provider(_hass, _today):
        return (choice,)

    set_profile_provider(None)
    set_supplier_provider(provider)
    asked: list[str] = []
    try:
        with patch(READER, return_value=snapshot):
            flow = hass.config_entries.flow
            result = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
            answers = {
                "welcome": {},
                "detected": {},
                "safety": SAFETY,
                "supplier": {"supplier_choice": choice.value},
                "supplier_terms": {"confirm_profile": True},
                "preferences": {},
                "summary": {},
            }
            while result["type"] is FlowResultType.FORM:
                step = result["step_id"]
                asked.append(step)
                assert step in answers, f"unexpected manual step {step}"
                result = await flow.async_configure(result["flow_id"], answers[step])
    finally:
        set_supplier_provider(None)
        set_profile_provider(None)

    assert "missing" not in asked
    assert {"safety", "supplier", "supplier_terms"} <= set(asked)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    for key, entity_id in detected.items():
        assert result["data"][key] == entity_id
    assert result["data"]["supplier_id"] == pick.supplier_id
    assert result["data"]["user_terms"]


@pytest.mark.parametrize("name", FIXTURES)
async def test_wizard_entry_over_a_fixture_loads_without_errors(
    hass: HomeAssistant, name: str, caplog
) -> None:
    """The entry the wizard builds from the detected sources sets up cleanly."""
    snapshot = ALL_SCENARIOS[name]().snapshot
    for st in snapshot.states:
        hass.states.async_set(st.entity_id, st.state, dict(st.attributes))
    detected = detected_source_entities(run_classifiers(snapshot))
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test Home",
        data={**SAFETY, **detected, "has_pv": True, "use_pv_forecast": False},
        options={},
        version=2,
    )
    entry.add_to_hass(hass)
    with caplog.at_level(logging.DEBUG):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert not errors, [r.getMessage() for r in errors]
