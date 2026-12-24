"""EV target SoC number: shows and writes the ``ev_target_soc`` option."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.alpha_ems_manager import _reload_unless_mode_only
from custom_components.alpha_ems_manager.const import PLATFORMS
from custom_components.alpha_ems_manager.ems.ev.const import (
    CONF_EV_CHARGE_LIMIT,
    CONF_EV_MIN_SOC,
    CONF_EV_TARGET_SOC,
    DEFAULT_EV_TARGET_SOC,
)
from custom_components.alpha_ems_manager.number import AlphaEmsEvTargetSocNumber


def _number(options: dict) -> AlphaEmsEvTargetSocNumber:
    entry = SimpleNamespace(entry_id="e1", title="EMS", options=dict(options))
    hass = MagicMock()

    def update(target, *, options):
        target.options = dict(options)

    hass.config_entries.async_update_entry.side_effect = update
    coord = SimpleNamespace(entry=entry, hass=hass)
    number = object.__new__(AlphaEmsEvTargetSocNumber)
    number.coordinator = coord
    return number


def test_number_platform_registered():
    assert "number" in PLATFORMS


def test_shows_option_as_percent_and_default():
    assert _number({CONF_EV_TARGET_SOC: 0.65}).native_value == 65.0
    assert _number({}).native_value == DEFAULT_EV_TARGET_SOC * 100
    assert _number({CONF_EV_TARGET_SOC: "bad"}).native_value is None


def test_range_is_0_to_100():
    number = _number({})
    assert number.native_min_value == 0.0
    assert number.native_max_value == 100.0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("value", "stored"), [(70, 0.7), (0, 0.0), (100, 1.0), (150, 1.0), (-5, 0.0)]
)
async def test_set_writes_option_once_clamped(value, stored):
    number = _number({"other": 1, CONF_EV_MIN_SOC: 0.0})
    await number.async_set_native_value(value)
    update = number.coordinator.hass.config_entries.async_update_entry
    assert update.call_count == 1
    assert number.coordinator.entry.options == {
        "other": 1,
        CONF_EV_MIN_SOC: 0.0,
        CONF_EV_TARGET_SOC: stored,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("options", "value"),
    [
        ({CONF_EV_CHARGE_LIMIT: 0.8}, 90),  # above the charge limit
        ({CONF_EV_MIN_SOC: 0.5}, 40),  # below the minimum SoC
        ({}, 10),  # below the default minimum (20 %)
    ],
)
async def test_set_refuses_what_the_form_rejects(options, value):
    number = _number(options)
    with pytest.raises(ServiceValidationError):
        await number.async_set_native_value(value)
    number.coordinator.hass.config_entries.async_update_entry.assert_not_called()
    assert number.coordinator.entry.options == options


@pytest.mark.asyncio
async def test_set_accepts_value_at_the_bounds():
    number = _number({CONF_EV_MIN_SOC: 0.5, CONF_EV_CHARGE_LIMIT: 0.9})
    await number.async_set_native_value(50)
    await number.async_set_native_value(90)
    assert number.coordinator.entry.options[CONF_EV_TARGET_SOC] == 0.9


@pytest.mark.asyncio
async def test_write_reaches_the_real_listener_and_reloads_once():
    """AC-3: the option write goes through the real update listener."""
    from unittest.mock import AsyncMock, patch

    number = _number({"a": 1})
    entry = number.coordinator.entry
    entry.entry_id = "e1"
    entry.data = {}
    hass_data: dict = {}
    listener = _reload_unless_mode_only(dict(entry.options), dict(entry.data))
    pending: list = []
    hass = number.coordinator.hass

    def update(target, *, options):
        target.options = dict(options)
        pending.append(listener(SimpleNamespace(data=hass_data), target))

    hass.config_entries.async_update_entry.side_effect = update
    import custom_components.alpha_ems_manager as integ

    with patch.object(integ, "async_reload_entry", new=AsyncMock()) as reload:
        await number.async_set_native_value(70)
        for task in pending:
            await task
    assert reload.await_count == 1
    assert entry.options[CONF_EV_TARGET_SOC] == 0.7
