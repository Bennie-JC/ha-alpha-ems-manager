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


def test_user_confirmed_record_shows_its_time_and_source() -> None:
    from custom_components.alpha_ems_manager.ems_runtime import tariff_auto_confirm

    coordinator = _coordinator()
    record = tariff_auto_confirm.user_confirmed_record("supplier-a", "contract-1")
    assert record["source"] == "user_confirmed"
    set_last_applied(coordinator.hass, "e1", record)
    sensor = _sensor(coordinator)
    assert sensor.native_value == datetime.fromisoformat(record["applied_at"])
    assert sensor.extra_state_attributes["supplier_id"] == "supplier-a"


def test_confirmation_without_record_is_not_no_period_applied() -> None:
    from custom_components.alpha_ems_manager.sensor_provider import (
        unavailable_reason,
    )

    coordinator = _coordinator()
    key = "ng_tariffs_updated"
    assert unavailable_reason(coordinator, key)["code"] == "no_period_applied"
    coordinator.entry.options = {"user_terms": {"confirmations": [{"version": 1}]}}
    assert unavailable_reason(coordinator, key) is None
    coordinator.entry.options = {"user_terms": {"confirmations": []}}
    assert unavailable_reason(coordinator, key)["code"] == "no_period_applied"


def test_record_user_confirmation_writes_store_and_mirror(monkeypatch) -> None:
    from custom_components.alpha_ems_manager.ems_runtime import tariff_auto_confirm

    saved: list[dict] = []

    class _Cache:
        def __init__(self, hass, entry_id) -> None:
            pass

        async def async_set_last_applied(self, record) -> None:
            saved.append(record)

    monkeypatch.setattr(tariff_auto_confirm, "RegistryCache", _Cache)
    hass = SimpleNamespace(data={})
    asyncio.run(
        tariff_auto_confirm.async_record_user_confirmation(hass, "e1", "s", "c")
    )
    assert saved[0]["source"] == "user_confirmed"
    assert sensor_module.last_applied(hass, "e1")["source"] == "user_confirmed"


def test_auto_record_carries_its_own_source() -> None:
    from datetime import date

    from custom_components.alpha_ems_manager.ems_runtime import tariff_auto_confirm

    new = SimpleNamespace(
        valid_from=date(2031, 1, 1),
        valid_to=None,
        version=1,
        supplier_id="s",
        contract_id="c",
    )
    record = tariff_auto_confirm._record(
        new, SimpleNamespace(data_version=1), "2031-01-01T00:00:00+00:00"
    )
    assert record["source"] == "auto_confirmed"


def test_flow_finish_records_only_a_changed_confirmation() -> None:
    from custom_components.alpha_ems_manager import config_flow

    created: list = []
    confirmed = {"confirmations": [{"version": 1}]}

    def _flow(old) -> SimpleNamespace:
        hass = SimpleNamespace(
            async_create_task=lambda coro: (created.append(1), coro.close())
        )
        return SimpleNamespace(
            hass=hass,
            config_entry=SimpleNamespace(entry_id="e1", options={"user_terms": old}),
        )

    record = config_flow.AlphaEmsOptionsFlow._record_confirmation_change
    record(_flow({}), {"user_terms": confirmed})
    assert created == [1]
    record(_flow(confirmed), {"user_terms": confirmed})  # unchanged
    record(_flow({}), {"user_terms": {"confirmations": []}})  # nothing confirmed
    record(_flow({}), {})  # cancelled / untouched
    assert created == [1]
