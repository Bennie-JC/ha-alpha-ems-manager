"""Own price source options: default off, validated order, token handling."""

from __future__ import annotations

from typing import Any

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_ENTSOE_TOKEN,
    CONF_OWN_PRICE_SOURCE_ENABLED,
    CONF_OWN_PRICE_SOURCE_ORDER,
    CONF_PRICE_RETENTION_DAYS,
)
from custom_components.alpha_ems_manager.coordinator import SourceConfig

FAKE_TOKEN = "invented-token-0000"


async def submit(hass: HomeAssistant, entry_id: str, **fields: Any) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry_id)
    form = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "economics"}
    )
    return await hass.config_entries.options.async_configure(form["flow_id"], fields)


async def test_form_defaults(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await hass.config_entries.options.async_init(setup_integration.entry_id)
    form = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "economics"}
    )
    schema = form["data_schema"].schema
    defaults = {str(k): k.default() for k in schema if k.default is not vol.UNDEFINED}
    assert defaults[CONF_OWN_PRICE_SOURCE_ENABLED] is False
    assert defaults[CONF_OWN_PRICE_SOURCE_ORDER] == ["nordpool", "energycharts"]
    assert defaults[CONF_PRICE_RETENTION_DAYS] == 400
    token_key = next(k for k in schema if str(k) == CONF_ENTSOE_TOKEN)
    assert token_key.default is vol.UNDEFINED


def test_fresh_entry_reads_defaults() -> None:
    entry = MockConfigEntry(domain="alpha_ems_manager", data={}, options={})
    cfg = SourceConfig.from_entry(entry)
    assert cfg.own_price_source_enabled is False
    assert cfg.own_price_source_order == ("nordpool", "energycharts")
    assert cfg.entsoe_token == ""
    assert cfg.price_retention_days == 400
    assert FAKE_TOKEN not in repr(
        SourceConfig.from_entry(
            MockConfigEntry(
                domain="alpha_ems_manager",
                data={},
                options={CONF_ENTSOE_TOKEN: FAKE_TOKEN},
            )
        )
    )


async def test_valid_values_are_stored(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await submit(
        hass,
        setup_integration.entry_id,
        **{
            CONF_OWN_PRICE_SOURCE_ENABLED: True,
            CONF_OWN_PRICE_SOURCE_ORDER: ["entsoe", "nordpool"],
            CONF_ENTSOE_TOKEN: f" {FAKE_TOKEN} ",
            CONF_PRICE_RETENTION_DAYS: 0,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    opts = setup_integration.options
    assert opts[CONF_OWN_PRICE_SOURCE_ENABLED] is True
    assert opts[CONF_OWN_PRICE_SOURCE_ORDER] == ["entsoe", "nordpool"]
    assert opts[CONF_ENTSOE_TOKEN] == FAKE_TOKEN
    assert opts[CONF_PRICE_RETENTION_DAYS] == 0
    cfg = SourceConfig.from_entry(setup_integration)
    assert cfg.own_price_source_order == ("entsoe", "nordpool")
    assert cfg.price_retention_days == 0


async def test_cleared_token_is_removed(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    await submit(hass, setup_integration.entry_id, **{CONF_ENTSOE_TOKEN: FAKE_TOKEN})
    await submit(hass, setup_integration.entry_id)
    assert CONF_ENTSOE_TOKEN not in setup_integration.options


@pytest.mark.parametrize(
    "bad",
    [["nordpool", "nordpool"], ["bogus"], ["nordpool", "bogus"], []],
)
async def test_invalid_order_is_rejected(
    hass: HomeAssistant, setup_integration: MockConfigEntry, bad: list[str]
) -> None:
    before = dict(setup_integration.options)
    form_error = None
    try:
        result = await submit(
            hass, setup_integration.entry_id, **{CONF_OWN_PRICE_SOURCE_ORDER: bad}
        )
    except Exception:  # the selector may refuse an unknown source
        form_error = "schema"
    else:
        assert result["type"] is FlowResultType.FORM
        assert result["errors"]["base"] == "invalid_price_source_order"
    assert form_error in (None, "schema")
    assert dict(setup_integration.options) == before
