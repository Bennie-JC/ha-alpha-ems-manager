"""The tariffs-updated sensor: state, attributes and platform registration."""

from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import EntityCategory

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.const import SENSOR_NG_TARIFFS_UPDATED
from custom_components.alpha_ems_manager.ems_runtime.tariff_applied import (
    set_candidate_version,
    set_last_applied,
)

RECORD = {
    "applied_at": "2031-03-04T05:06:07+00:00",
    "valid_from": "2031-04-01",
    "valid_to": None,
    "version": 3,
    "supplier_id": "supplier-a",
    "contract_id": "contract-1",
    "catalogue_data_version": 12,
}


def _coordinator() -> SimpleNamespace:
    return SimpleNamespace(
        hass=SimpleNamespace(data={}),
        last_update_success=True,
        entry=SimpleNamespace(entry_id="e1", title="t", data={}, options={}),
    )


async def _added(coordinator) -> list:
    added: list = []

    async def _no_texts(_hass) -> None:
        return None

    original = sensor_module.async_load_steering_texts
    original_cleanup = sensor_module.remove_sensor_registry_entries
    sensor_module.async_load_steering_texts = _no_texts
    # No hass and no registry here; the orphan cleanup (#2075) is tested elsewhere.
    sensor_module.remove_sensor_registry_entries = lambda *_args: None
    try:
        await sensor_module.async_setup_entry(
            None,
            SimpleNamespace(runtime_data=coordinator),
            lambda entities: added.extend(entities),
        )
    finally:
        sensor_module.async_load_steering_texts = original
        sensor_module.remove_sensor_registry_entries = original_cleanup
    return added


def _sensor(coordinator):
    found = [
        e
        for e in asyncio.run(_added(coordinator))
        if e.entity_description.key == SENSOR_NG_TARIFFS_UPDATED
    ]
    assert len(found) == 1
    return found[0]


def test_unknown_before_any_period_was_applied() -> None:
    sensor = _sensor(_coordinator())
    assert sensor.native_value is None
    assert sensor.extra_state_attributes["unavailable_reason"] == "no_period_applied"
    assert sensor.available


def test_state_and_attributes_after_an_applied_period() -> None:
    coordinator = _coordinator()
    set_last_applied(coordinator.hass, "e1", RECORD)
    sensor = _sensor(coordinator)
    assert sensor.native_value == datetime.fromisoformat(RECORD["applied_at"])
    assert sensor.extra_state_attributes == {
        "effective_from": "2031-04-01",
        "effective_to": None,
        "supplier_id": "supplier-a",
        "contract_id": "contract-1",
        "profile_version": 3,
        "catalogue_data_version": 12,
    }


def test_attributes_never_carry_an_amount() -> None:
    coordinator = _coordinator()
    set_last_applied(coordinator.hass, "e1", {**RECORD, "price_eur": 0.3})
    attrs = _sensor(coordinator).extra_state_attributes
    assert not any("eur" in key or "price" in key for key in attrs)


def test_a_malformed_applied_at_reports_none() -> None:
    for broken in ({"applied_at": "not a time"}, {"applied_at": None}, {}):
        coordinator = _coordinator()
        record = {k: v for k, v in RECORD.items() if k != "applied_at"}
        set_last_applied(coordinator.hass, "e1", {**record, **broken})
        sensor = _sensor(coordinator)
        assert sensor.native_value is None
        assert sensor.extra_state_attributes["supplier_id"] == "supplier-a"


def test_other_entry_record_is_not_shown() -> None:
    coordinator = _coordinator()
    set_last_applied(coordinator.hass, "other", RECORD)
    assert _sensor(coordinator).native_value is None


def test_description_is_a_diagnostic_timestamp() -> None:
    sensor = _sensor(_coordinator())
    assert sensor.entity_description.device_class is SensorDeviceClass.TIMESTAMP
    assert sensor.entity_description.entity_category is EntityCategory.DIAGNOSTIC
    assert sensor.unique_id == f"e1_{SENSOR_NG_TARIFFS_UPDATED}"


def test_a_cached_registry_update_is_visible_as_an_attribute() -> None:
    coordinator = _coordinator()
    set_candidate_version(coordinator.hass, "e1", 4)
    assert _sensor(coordinator).extra_state_attributes["registry_update_version"] == 4
    set_last_applied(coordinator.hass, "e1", RECORD)
    attrs = _sensor(coordinator).extra_state_attributes
    assert attrs["registry_update_version"] == 4
    assert attrs["supplier_id"] == "supplier-a"


def test_no_update_attribute_without_a_cached_candidate() -> None:
    attrs = _sensor(_coordinator()).extra_state_attributes
    assert "registry_update_version" not in attrs
