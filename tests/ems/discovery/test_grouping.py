"""Pseudo-device grouping of device-less entities."""

from custom_components.alpha_ems_manager.ems.discovery.classify import (
    battery_inverter,
    grid_pv,
)
from custom_components.alpha_ems_manager.ems.discovery.grouping import (
    WEAK_WEIGHT,
    group_deviceless,
    is_pseudo_id,
)
from custom_components.alpha_ems_manager.ems.discovery.snapshot import (
    DeviceSnap,
    EntitySnap,
    RegistrySnapshot,
)


def _e(eid, entry="e1", device=None):
    return EntitySnap(
        entity_id=eid,
        device_id=device,
        config_entry_id=entry,
        domain="sensor",
        device_class="power",
        unit="W",
    )


def _snapshot(entities, devices=()):
    return RegistrySnapshot((), tuple(devices), tuple(entities), ())


MODBUS = [
    _e("sensor.acme_inv_power"),
    _e("sensor.acme_inv_voltage"),
    _e("sensor.acme_meter_power"),
]


def test_entities_sharing_entry_and_prefix_form_one_pseudo_device():
    groups = group_deviceless(MODBUS)
    assert len(groups) == 1
    (g,) = groups.values()
    assert is_pseudo_id(g.pseudo_id)
    assert g.prefix == "acme"
    assert len(g.entity_ids) == 3


def test_grouping_is_flagged_weak():
    (g,) = group_deviceless(MODBUS).values()
    assert g.weak is True
    assert g.weight == WEAK_WEIGHT < 0.5


def test_different_entry_or_prefix_never_merges():
    ents = [
        _e("sensor.acme_a", "e1"),
        _e("sensor.acme_b", "e2"),
        _e("sensor.zeta_a", "e1"),
        _e("sensor.zeta_b", "e2"),
    ]
    assert group_deviceless(ents) == {}


def test_missing_entry_and_singletons_are_not_grouped():
    ents = [_e("sensor.acme_a", None), _e("sensor.acme_b", None), _e("sensor.solo_x")]
    assert group_deviceless(ents) == {}


def test_real_devices_are_never_merged():
    ents = [
        _e("sensor.acme_a", device="d1"),
        _e("sensor.acme_b", device="d1"),
        _e("sensor.acme_c"),
        _e("sensor.acme_d"),
    ]
    groups = group_deviceless(ents)
    (g,) = groups.values()
    assert g.entity_ids == ("sensor.acme_c", "sensor.acme_d")


def test_both_views_expose_pseudo_devices_next_to_real_ones():
    ents = [*MODBUS, _e("sensor.real_a", device="d1"), _e("sensor.real_b", device="d1")]
    snap = _snapshot(ents, [DeviceSnap("d1", "Real")])
    for view in (grid_pv._View(snap), battery_inverter._View(snap)):
        real = [k for k in view.by_device if not is_pseudo_id(k)]
        pseudo = [k for k in view.by_device if is_pseudo_id(k)]
        assert real == ["d1"]
        assert len(pseudo) == 1
        assert len(view.by_device["d1"]) == 2
        assert len(view.by_device[pseudo[0]]) == 3


def test_all_device_fixture_has_no_pseudo_devices():
    ents = [_e("sensor.a_x", device="d1"), _e("sensor.a_y", device="d1")]
    view = grid_pv._View(_snapshot(ents, [DeviceSnap("d1")]))
    assert list(view.by_device) == ["d1"]
    assert view.pseudo_devices == {}


def _fixture(entry):
    def p(eid, name, dc="power"):
        return EntitySnap(
            entity_id=eid,
            config_entry_id=entry,
            domain="sensor",
            device_class=dc,
            unit="W",
            original_name=name,
        )

    return _snapshot(
        [
            p("sensor.acme_grid", "Grid power"),
            p("sensor.acme_solar", "Solar power"),
            p("sensor.acme_inverter", "Inverter power"),
        ]
    )


def test_pseudo_devices_do_not_change_pv_and_inverter_results():
    with_entry, without = _fixture("e1"), _fixture(None)
    v1, v2 = grid_pv._View(with_entry), grid_pv._View(without)
    assert v1.pseudo_devices and not v2.pseudo_devices
    # Device-less PV sensors take part with or without grouping; only the
    # ref differs (the group id versus the pooled device-less bucket).
    pv1, pv2 = grid_pv._pv(v1, set()), grid_pv._pv(v2, set())
    assert [p.power_entity.value for p in pv1] == ["sensor.acme_inverter"]
    assert [p.power_entity.value for p in pv2] == ["sensor.acme_inverter"]
    b1, b2 = battery_inverter._View(with_entry), battery_inverter._View(without)
    assert battery_inverter._inverter_devices(b1) == (
        battery_inverter._inverter_devices(b2)
    )
