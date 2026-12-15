"""Dashboard device cards list only relevant entities."""

from __future__ import annotations

from types import SimpleNamespace

from custom_components.alpha_ems_manager.ems.discovery.snapshot import (
    EntitySnap,
    RegistrySnapshot,
)
from custom_components.alpha_ems_manager.ems_runtime import device_functions as df
from custom_components.alpha_ems_manager.ems_runtime.dashboard_sync import (
    _device_views,
)


def _e(eid, **kw):
    return EntitySnap(entity_id=eid, device_id="dev1", **kw)


def _plug():
    return [
        _e("sensor.p_power", original_device_class="power"),
        _e("sensor.p_energy", device_class="energy"),
        _e("button.p_identify"),
        _e("number.p_limit"),
        _e("sensor.p_wifi", entity_category="diagnostic"),
        _e("sensor.p_hidden_power", device_class="power", hidden=True),
        _e("sensor.p_off_power", device_class="power", disabled=True),
        _e("sensor.p_temp", device_class="temperature"),
        _e("switch.p_relay"),
    ]


def test_plug_keeps_only_power_and_energy_sensors(monkeypatch):
    monkeypatch.setattr(
        df,
        "classify_appliance",
        lambda s, ids: SimpleNamespace(value="other", confidence=None),
    )
    snap = RegistrySnapshot(entities=tuple(_plug()))
    res = df.compute_device_functions(
        snap, {df.CONF_DEVICE_ROLES: {"sensor.p_energy": "base"}}
    )
    r = res["sensor.p_energy"]
    assert r.card_entity_ids == ("sensor.p_energy", "sensor.p_power")
    assert len(r.entity_ids) == len(_plug())


def test_switchable_load_keeps_first_switch_only():
    ents = [
        *_plug(),
        _e("switch.a_first"),
        _e("switch.z_cat", entity_category="config"),
    ]
    kept = df.card_entity_ids(ents, "boiler")
    assert kept == ("sensor.p_energy", "sensor.p_power", "switch.a_first")


def test_switch_skipped_when_first_is_disabled_uses_next():
    ents = [_e("switch.a", disabled=True), _e("switch.b")]
    assert df.card_entity_ids(ents, "ev_charger") == ("switch.b",)


def test_diagnostics_only_device_has_no_card():
    ents = [_e("sensor.d_wifi", entity_category="diagnostic"), _e("button.d_id")]
    assert df.card_entity_ids(ents, "other") == ()
    result = df.DeviceFunction("d", None, "other", "base", None, ("sensor.d_wifi",))
    coord = SimpleNamespace(device_functions={"x": result})
    assert (
        _device_views(
            coord, SimpleNamespace(states=SimpleNamespace(get=lambda e: None))
        )[0].entity_ids
        == ()
    )
