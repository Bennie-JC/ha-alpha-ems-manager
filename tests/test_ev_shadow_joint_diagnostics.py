"""The ``ev_shadow_joint`` diagnostics block: option gate and per-status shape."""

from __future__ import annotations

import json

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.insight import shadow_joint as sj
from custom_components.alpha_ems_manager.ems.insight.shadow_joint_report import (
    shadow_joint_block,
)

OK = sj.ShadowJointResult(
    status="ok",
    net_cost_eur=1.23,
    ev_kwh=8.0,
    boiler_kwh=2.5,
    battery_charge_kwh=3.0,
    battery_discharge_kwh=1.5,
    export_kwh=4.0,
    dead_band_steps=[1, 2, 3],
    need_source="soc",
    import_limit_kw=11.0,
    import_limit_source="option",
)


async def _payload(hass, entry, option, joint):
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "ev_shadow_joint_enabled": option}
    )
    # Set the attribute on the coordinator that diagnostics will read.
    entry.runtime_data.ems_shadow.shadow_joint = joint
    return await async_get_config_entry_diagnostics(hass, entry)


async def test_option_off_key_absent_for_any_value(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    for joint in (None, OK, sj.skipped("x"), sj.failed(ValueError())):
        payload = await _payload(hass, setup_integration, False, joint)
        assert "ev_shadow_joint" not in payload


async def test_option_on_none_is_skipped_not_run(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    payload = await _payload(hass, setup_integration, True, None)
    assert payload["ev_shadow_joint"] == {"status": "skipped", "reason": "not_run"}


async def test_option_on_skipped_carries_reason(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    payload = await _payload(
        hass, setup_integration, True, sj.skipped(sj.REASON_NO_EV_SPEC)
    )
    assert payload["ev_shadow_joint"] == {"status": "skipped", "reason": "no_ev_spec"}


async def test_option_on_ok_has_all_fields_and_keeps_existing_keys(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    base = await _payload(hass, setup_integration, False, None)
    payload = await _payload(hass, setup_integration, True, OK)
    assert payload["ev_shadow_joint"] == {
        "status": "ok",
        "shadow_net_cost_eur": 1.23,
        "ev_kwh": 8.0,
        "boiler_kwh": 2.5,
        "battery_charge_kwh": 3.0,
        "battery_discharge_kwh": 1.5,
        "export_kwh": 4.0,
        "dead_band_count": 3,
        "need_source": "soc",
        "import_limit_kw": 11.0,
        "import_limit_source": "option",
    }
    # Only the new key is added; no existing key is removed or renamed.
    assert set(payload) - set(base) == {"ev_shadow_joint"}
    assert set(base) <= set(payload)
    json.dumps(payload["ev_shadow_joint"])


async def test_option_on_failed_has_no_values(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    payload = await _payload(hass, setup_integration, True, sj.failed(ValueError()))
    assert payload["ev_shadow_joint"] == {"status": "failed", "reason": "ValueError"}


def test_ok_block_has_no_entity_ids_or_location():
    text = json.dumps(shadow_joint_block(OK))
    assert "sensor." not in text and "lat" not in text and "token" not in text


def test_dead_band_count_unknown_stays_none():
    block = shadow_joint_block(sj.ShadowJointResult(status="ok"))
    assert block["dead_band_count"] is None
    assert block["need_source"] is None


def test_unknown_import_limit_renders_null_and_unknown():
    res = sj.ShadowJointResult(
        status="ok", import_limit_kw=None, import_limit_source="unknown"
    )
    block = shadow_joint_block(res)
    assert block["import_limit_kw"] is None
    assert block["import_limit_source"] == "unknown"
    json.dumps(block)
