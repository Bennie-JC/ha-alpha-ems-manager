"""Throughput-cost default 0.005: migration 2.5 -> 2.6 and the missed-value fallback."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import _migrate_2_5_to_2_6
from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH as KEY,
)
from custom_components.alpha_ems_manager.const import (
    DEFAULT_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
    DOMAIN,
)
from custom_components.alpha_ems_manager.ems.optimizer.params import (
    PARAM_WEAR,
    resolve_parameters,
)
from custom_components.alpha_ems_manager.ems_bridge import resolved_wear_eur_per_kwh


def _migrate(hass, options):
    entry = MockConfigEntry(
        domain=DOMAIN, version=2, minor_version=5, data={}, options=options
    )
    entry.add_to_hass(hass)
    _migrate_2_5_to_2_6(hass, entry)
    return entry


async def test_a_stored_zero_is_dropped_so_the_new_default_applies(hass):
    entry = _migrate(hass, {KEY: 0.0, "other": 1})
    assert KEY not in entry.options
    assert entry.options["other"] == 1
    assert entry.options["migration_backup"]["dropped"] == [
        {"key": KEY, "value": 0.0, "target": None}
    ]
    assert entry.minor_version == 6


@pytest.mark.parametrize("value", [0.02, 0.5, 0.001])
async def test_a_deliberately_set_value_is_kept(hass, value):
    entry = _migrate(hass, {KEY: value})
    assert entry.options[KEY] == value
    assert entry.minor_version == 6


async def test_an_entry_without_the_key_is_left_alone(hass):
    entry = _migrate(hass, {"other": 1})
    # Only the (empty) backup marker is added; nothing was dropped.
    assert entry.options["other"] == 1
    assert entry.options["migration_backup"]["dropped"] == []
    assert set(entry.options) == {"other", "migration_backup"}
    assert entry.minor_version == 6


def _wear(options):
    """The missed-value wear exactly as the runtime resolves it (one resolver)."""
    resolved = resolve_parameters(options)[PARAM_WEAR].value
    coord = SimpleNamespace(
        config=SimpleNamespace(battery_throughput_cost_eur_per_kwh=resolved),
        entry=SimpleNamespace(data={}, options=options),
    )
    return resolved_wear_eur_per_kwh(coord)


def test_missed_wear_falls_back_to_the_default_constant():
    assert _wear({}) == DEFAULT_BATTERY_THROUGHPUT_COST_EUR_PER_KWH == 0.005
    assert _wear({KEY: "junk"}) == DEFAULT_BATTERY_THROUGHPUT_COST_EUR_PER_KWH
    assert _wear({KEY: 0.0}) == 0.0
    assert _wear({KEY: 0.03}) == 0.03
