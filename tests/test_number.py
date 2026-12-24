"""EV target SoC number: shows and writes the ``ev_target_soc`` option."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager.const import PLATFORMS
from custom_components.alpha_ems_manager.ems.ev.const import (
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
    number = _number({"other": 1})
    await number.async_set_native_value(value)
    update = number.coordinator.hass.config_entries.async_update_entry
    assert update.call_count == 1
    assert number.coordinator.entry.options == {"other": 1, CONF_EV_TARGET_SOC: stored}
