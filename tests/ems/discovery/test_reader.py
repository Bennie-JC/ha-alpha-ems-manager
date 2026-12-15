"""Registry reader adapter: synthetic registry entries to RegistrySnapshot."""

from __future__ import annotations

import ast
from pathlib import Path
from unittest.mock import patch

from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.ems.discovery.reader import (
    async_read_snapshot,
)

PKG = Path(__file__).resolve().parents[3] / "custom_components" / "alpha_ems_manager"
READER = PKG / "ems" / "discovery" / "reader.py"


async def test_snapshot_from_synthetic_registries(hass):
    entry = MockConfigEntry(domain="acme", title="Acme")
    entry.add_to_hass(hass)
    dev_reg = dr.async_get(hass)
    hub = dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("acme", "hub")},
        name="Hub",
    )
    dev = dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("acme", "bat")},
        name="Battery",
        manufacturer="Acme",
        model="B1",
        sw_version="1.2",
        via_device=("acme", "hub"),
    )
    ent_reg = er.async_get(hass)
    ent_reg.async_get_or_create(
        "sensor",
        "acme",
        "soc",
        suggested_object_id="soc",
        config_entry=entry,
        device_id=dev.id,
        original_device_class="battery",
        unit_of_measurement="%",
        translation_key="soc_key",
        capabilities={"state_class": "measurement"},
    )
    ent_reg.async_get_or_create(
        "sensor",
        "acme",
        "off",
        suggested_object_id="off",
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    ent_reg.async_get_or_create(
        "sensor",
        "acme",
        "hid",
        suggested_object_id="hid",
        hidden_by=er.RegistryEntryHider.USER,
    )
    hass.states.async_set("sensor.soc", "55", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.off", "1")

    snap = await async_read_snapshot(hass)

    assert [(c.entry_id, c.domain, c.title) for c in snap.config_entries] == [
        (entry.entry_id, "acme", "Acme")
    ]
    by_id = {d.device_id: d for d in snap.devices}
    d = by_id[dev.id]
    assert (d.manufacturer, d.model, d.sw_version) == ("Acme", "B1", "1.2")
    assert d.via_device_id == hub.id
    assert d.config_entry_ids == (entry.entry_id,)

    ents = {e.entity_id: e for e in snap.entities}
    assert set(ents) == {"sensor.soc", "sensor.hid"}
    soc = ents["sensor.soc"]
    assert soc.domain == "sensor"
    assert soc.platform == "acme"
    assert soc.device_id == dev.id
    assert soc.device_class == soc.original_device_class == "battery"
    assert soc.unit == "%"
    assert soc.translation_key == "soc_key"
    assert soc.entity_category is None
    assert soc.capabilities == (("state_class", "measurement"),)
    assert not soc.hidden
    assert ents["sensor.hid"].hidden

    assert [s.entity_id for s in snap.states] == ["sensor.soc"]
    assert snap.states[0].state == "55"
    assert snap.states[0].attributes == (("unit_of_measurement", "%"),)


async def test_snapshot_carries_areas_and_user_given_names(hass):
    entry = MockConfigEntry(domain="acme", title="Acme")
    entry.add_to_hass(hass)
    area_reg = ar.async_get(hass)
    kitchen = area_reg.async_create("Kitchen")
    garage = area_reg.async_create("Garage")
    dev_reg = dr.async_get(hass)
    in_kitchen = dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("acme", "a")},
        name="Raw A",
    )
    dev_reg.async_update_device(
        in_kitchen.id, name_by_user="Fridge", area_id=kitchen.id
    )
    no_area = dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("acme", "b")},
        name="Raw B",
    )
    ent_reg = er.async_get(hass)
    ent_reg.async_get_or_create(
        "sensor",
        "acme",
        "ov",
        suggested_object_id="ov",
        config_entry=entry,
        device_id=in_kitchen.id,
    )
    ent_reg.async_update_entity("sensor.ov", area_id=garage.id, name="Override")
    ent_reg.async_get_or_create(
        "sensor",
        "acme",
        "plain",
        suggested_object_id="plain",
        config_entry=entry,
        device_id=no_area.id,
    )

    snap = await async_read_snapshot(hass)

    devs = {d.device_id: d for d in snap.devices}
    assert devs[in_kitchen.id].area_id == kitchen.id
    assert devs[in_kitchen.id].name_by_user == "Fridge"
    assert devs[in_kitchen.id].name == "Fridge"  # merged name unchanged
    assert devs[no_area.id].area_id is None
    assert devs[no_area.id].name_by_user is None
    ents = {e.entity_id: e for e in snap.entities}
    assert (ents["sensor.ov"].area_id, ents["sensor.ov"].name) == (
        garage.id,
        "Override",
    )
    assert (ents["sensor.plain"].area_id, ents["sensor.plain"].name) == (None, None)
    expected = sorted([(kitchen.id, "Kitchen"), (garage.id, "Garage")])
    assert [(a.area_id, a.name) for a in snap.areas] == expected
    hash(snap)


async def test_empty_registries(hass):
    snap = await async_read_snapshot(hass)
    assert snap.entities == ()
    assert snap.config_entries == ()


def test_reader_makes_no_write_call():
    tree = ast.parse(READER.read_text())
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, ast.Name):
            names.add(node.id)
    for name in names:
        assert not name.startswith("async_update"), name
        assert name not in {"async_call", "async_save", "async_delay_save"}, name
    assert "ConfigEntryState" not in READER.read_text()


def test_package_init_does_not_import_reader():
    init = (READER.parent / "__init__.py").read_text()
    assert "reader" not in init


async def test_own_platform_entities_are_absent(hass):
    ent_reg = er.async_get(hass)
    ent_reg.async_get_or_create("sensor", DOMAIN, "own", suggested_object_id="own_soc")
    ent_reg.async_get_or_create("sensor", "acme", "soc", suggested_object_id="soc")
    hass.states.async_set("sensor.own_soc", "50")
    hass.states.async_set("sensor.soc", "55")

    snap = await async_read_snapshot(hass)

    assert [e.entity_id for e in snap.entities] == ["sensor.soc"]
    assert [s.entity_id for s in snap.states] == ["sensor.soc"]


async def test_new_registry_facts_are_read(hass):
    entry = MockConfigEntry(domain="acme", title="Acme")
    entry.add_to_hass(hass)
    area = ar.async_get(hass).async_create("Garage")
    dev_reg = dr.async_get(hass)
    dev = dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("acme", "bat")},
        name="Battery",
        hw_version="hw2",
    )
    dev_reg.async_update_device(dev.id, area_id=area.id, name_by_user="My battery")
    ent_reg = er.async_get(hass)
    ent_reg.async_get_or_create(
        "sensor",
        "acme",
        "uid-1",
        suggested_object_id="soc",
        config_entry=entry,
        device_id=dev.id,
        has_entity_name=True,
    )
    ent_reg.async_update_entity("sensor.soc", area_id=area.id, name="Charge")

    snap = await async_read_snapshot(hass)

    d = snap.devices[0]
    assert (d.area_id, d.hw_version, d.name_by_user) == (
        area.id,
        "hw2",
        "My battery",
    )
    assert d.entry_type is None
    e = snap.entities[0]
    assert e.unique_id == "uid-1"
    assert e.config_entry_id == entry.entry_id
    assert e.area_id == area.id
    assert e.has_entity_name is True
    assert e.name == "Charge"


async def test_new_fields_default_to_none_when_attributes_are_missing(hass):
    class _Bare:
        entity_id = "sensor.bare"
        platform = "acme"

    class _BareDevice:
        id = "dev1"

    ent_reg = er.async_get(hass)
    dev_reg = dr.async_get(hass)
    with (
        patch.object(ent_reg, "entities", {"sensor.bare": _Bare()}),
        patch.object(dev_reg, "devices", {"dev1": _BareDevice()}),
    ):
        snap = await async_read_snapshot(hass)

    e = snap.entities[0]
    assert (e.area_id, e.unique_id, e.config_entry_id) == (None, None, None)
    assert (e.has_entity_name, e.name) == (None, None)
    d = snap.devices[0]
    assert (d.area_id, d.hw_version, d.entry_type, d.name_by_user) == (
        None,
        None,
        None,
        None,
    )


def test_new_snapshot_fields_are_optional():
    from custom_components.alpha_ems_manager.ems.discovery.snapshot import (
        DeviceSnap,
        EntitySnap,
    )

    assert EntitySnap(entity_id="sensor.x").unique_id is None
    assert DeviceSnap(device_id="d").area_id is None


async def test_reader_excludes_own_entities_by_every_rule(hass):
    from custom_components.alpha_ems_manager.ems.discovery.reader import (
        build_own_context,
    )

    own_entry = MockConfigEntry(domain=DOMAIN, title="Alpha EMS")
    own_entry.add_to_hass(hass)
    other = MockConfigEntry(domain="acme", title="Acme")
    other.add_to_hass(hass)
    ent_reg = er.async_get(hass)
    ent_reg.async_get_or_create(
        "sensor", DOMAIN, f"{own_entry.entry_id}_a", suggested_object_id="own_a"
    )
    # Foreign platform, but registered under this integration's entry.
    ent_reg.async_get_or_create(
        "sensor",
        "acme",
        "b",
        suggested_object_id="own_b",
        config_entry=own_entry,
    )
    # Foreign platform with an own-style unique id.
    ent_reg.async_get_or_create(
        "sensor",
        "acme",
        f"{own_entry.entry_id}_c",
        suggested_object_id="own_c",
        config_entry=other,
    )
    ent_reg.async_get_or_create(
        "sensor", "acme", "soc", suggested_object_id="soc", config_entry=other
    )
    hass.states.async_set("sensor.alpha_ems_yaml_only", "1")
    hass.states.async_set("sensor.soc", "50")
    hass.states.async_set("sensor.own_a", "1")

    assert build_own_context(hass).config_entry_ids == frozenset({own_entry.entry_id})
    snap = await async_read_snapshot(hass)
    assert [e.entity_id for e in snap.entities] == ["sensor.soc"]
    assert [s.entity_id for s in snap.states] == ["sensor.soc"]


class _FakeDevice:
    """Device double whose deprecated ``config_entries`` must not be read."""

    id = "dev1"
    config_entry_id = "entry-a"
    is_composite_device = False

    @property
    def config_entries(self):
        raise AssertionError("deprecated config_entries was read")


async def _read_with_devices(hass, devices):
    dev_reg = dr.async_get(hass)
    with patch.object(dev_reg, "devices", devices):
        return await async_read_snapshot(hass)


async def test_config_entry_id_is_used_without_reading_deprecated_field(hass):
    snap = await _read_with_devices(hass, {"dev1": _FakeDevice()})
    assert snap.devices[0].config_entry_ids == ("entry-a",)


async def test_config_entries_fallback_without_config_entry_id(hass):
    class _Old:
        id = "dev1"
        config_entries = frozenset({"b", "a"})

    snap = await _read_with_devices(hass, {"dev1": _Old()})
    assert snap.devices[0].config_entry_ids == ("a", "b")


async def test_composite_device_reads_all_config_entries(hass):
    class _Composite:
        id = "dev1"
        config_entry_id = "a"
        is_composite_device = True
        config_entries = frozenset({"c", "a", "b"})

    snap = await _read_with_devices(hass, {"dev1": _Composite()})
    assert snap.devices[0].config_entry_ids == ("a", "b", "c")


async def test_real_registry_read_logs_no_config_entries_warning(hass, caplog):
    import logging

    import pytest

    if not hasattr(dr.DeviceEntry, "config_entry_id"):
        pytest.skip("installed HA has no DeviceEntry.config_entry_id")
    entry = MockConfigEntry(domain="acme", title="Acme")
    entry.add_to_hass(hass)
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("acme", "hub")}, name="Hub"
    )
    with caplog.at_level(logging.WARNING):
        snap = await async_read_snapshot(hass)
    assert snap.devices[0].config_entry_ids == (entry.entry_id,)
    assert not [r for r in caplog.records if "config_entries" in r.getMessage()]


class _IterOnlyDevices:
    """New-HA ``devices`` view: iterating yields entries, mapping use is deprecated."""

    def __init__(self, *entries):
        self._entries = entries

    def __iter__(self):
        return iter(self._entries)

    def values(self):
        raise AssertionError("deprecated devices.values() was called")

    def __getitem__(self, key):
        raise AssertionError("deprecated devices[...] was used")

    def get(self, key, default=None):
        raise AssertionError("deprecated devices.get() was called")


async def test_iterable_devices_view_is_read_without_mapping_access(hass):
    snap = await _read_with_devices(hass, _IterOnlyDevices(_FakeDevice()))
    assert [d.device_id for d in snap.devices] == ["dev1"]
    assert snap.devices[0].config_entry_ids == ("entry-a",)


async def test_dict_devices_and_iterable_view_give_the_same_snapshot(hass):
    old = await _read_with_devices(hass, {"dev1": _FakeDevice()})
    new = await _read_with_devices(hass, _IterOnlyDevices(_FakeDevice()))
    assert old.devices == new.devices


async def test_empty_iterable_devices_view(hass):
    snap = await _read_with_devices(hass, _IterOnlyDevices())
    assert snap.devices == ()
