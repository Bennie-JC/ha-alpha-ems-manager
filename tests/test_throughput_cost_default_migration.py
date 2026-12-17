"""Throughput-cost override: migration 2.5 -> 2.6 and the missed-value wear resolver."""

from __future__ import annotations

import math
from types import SimpleNamespace

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import _migrate_2_5_to_2_6
from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH as KEY,
)
from custom_components.alpha_ems_manager.const import (
    DEFAULT_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT,
    DOMAIN,
    FALLBACK_WEAR_EUR_PER_DC_KWH,
    LEGACY_UNTOUCHED_WEAR_DEFAULT,
)
from custom_components.alpha_ems_manager.ems.optimizer.margins import (
    wear_dc_from_ac_option,
)
from custom_components.alpha_ems_manager.ems_bridge import resolved_wear_dc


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
    coord = SimpleNamespace(
        config=SimpleNamespace(battery_capacity_kwh=None),
        entry=SimpleNamespace(data={}, options=options),
    )
    return resolved_wear_dc(coord).eur_per_dc_kwh


def test_missed_wear_falls_back_to_the_resolver_constant():
    assert _wear({}) == FALLBACK_WEAR_EUR_PER_DC_KWH == 0.06
    assert _wear({KEY: "junk"}) == FALLBACK_WEAR_EUR_PER_DC_KWH
    # A stored 0.0 is inert: the stored value is only a floor.
    assert _wear({KEY: 0.0}) == FALLBACK_WEAR_EUR_PER_DC_KWH
    eta = math.sqrt(DEFAULT_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT / 100.0)
    # With an unknown investment the result is max(fallback, floor).
    assert _wear({KEY: 0.03}) == pytest.approx(
        max(FALLBACK_WEAR_EUR_PER_DC_KWH, wear_dc_from_ac_option(0.03, eta, eta))
    )
    assert _wear({KEY: 0.02}) == FALLBACK_WEAR_EUR_PER_DC_KWH
    assert _wear({KEY: 0.1}) == pytest.approx(wear_dc_from_ac_option(0.1, eta, eta))


def test_the_legacy_untouched_default_is_only_a_migration_marker():
    assert LEGACY_UNTOUCHED_WEAR_DEFAULT == 0.005


def test_a_stored_zero_floor_gives_the_same_value_as_no_option():
    """0.0 is inert as a floor, with and without a known investment."""
    for base in ({}, {"battery_investment_eur": 11000}):
        with_zero = resolved_wear_dc(
            SimpleNamespace(
                config=SimpleNamespace(battery_capacity_kwh=22.8),
                entry=SimpleNamespace(data={}, options={**base, KEY: 0.0}),
            )
        )
        without = resolved_wear_dc(
            SimpleNamespace(
                config=SimpleNamespace(battery_capacity_kwh=22.8),
                entry=SimpleNamespace(data={}, options=dict(base)),
            )
        )
        assert with_zero.eur_per_dc_kwh == without.eur_per_dc_kwh
        assert with_zero.source == without.source
        assert with_zero.source != "floor"
        assert with_zero.inputs["floor_binding"] is False
