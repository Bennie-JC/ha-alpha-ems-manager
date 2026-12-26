"""The EV target number is gone: setup adds nothing and drops its registry entry."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import config_flow
from custom_components.alpha_ems_manager.config_flow import (
    _ev_vehicle_schema,
    _validate_ev_vehicle,
)
from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.number import async_setup_entry


@pytest.mark.parametrize("target", [0.2, 0.8, 0.95, 1.0])
def test_any_target_at_or_above_minimum_is_accepted(target):
    """AC-1: no charge-limit rule is left; only min <= target remains."""
    assert _validate_ev_vehicle({"ev_min_soc": 0.2, "ev_target_soc": target}) == {}


def test_target_below_minimum_is_still_refused():
    errors = _validate_ev_vehicle({"ev_min_soc": 0.5, "ev_target_soc": 0.4})
    assert errors == {"ev_min_soc": "ev_min_soc_above_target"}


def test_form_has_no_charge_limit_field():
    keys = {
        str(k) for k in _ev_vehicle_schema(lambda key, default=None: default).schema
    }
    assert "ev_charge_limit" not in keys
    assert "ev_target_soc" in keys
    assert "ev_charge_limit" not in config_flow._EV_VEHICLE_KEYS


async def test_setup_adds_nothing_and_removes_stale_registry_entry(hass):
    """AC-2: no entity is created; the old registry entry is removed once."""
    entry = MockConfigEntry(domain=DOMAIN, entry_id="e1")
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    stale = registry.async_get_or_create(
        "number", DOMAIN, "e1_ev_target_soc", config_entry=entry
    )
    other = registry.async_get_or_create(
        "number", DOMAIN, "e1_something_else", config_entry=entry
    )
    add = MagicMock()
    await async_setup_entry(hass, entry, add)
    add.assert_not_called()
    assert registry.async_get(stale.entity_id) is None
    assert registry.async_get(other.entity_id) is not None
    # A second setup with nothing left is a no-op.
    await async_setup_entry(hass, entry, add)
