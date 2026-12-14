"""Display-name resolver: one test per precedence step."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.discovery import display as module
from custom_components.alpha_ems_manager.ems.discovery.display import (
    DisplayInfo,
    resolve_display,
)
from custom_components.alpha_ems_manager.ems.discovery.snapshot import (
    AreaSnap,
    DeviceSnap,
    EntitySnap,
    RegistrySnapshot,
)

AREAS = (AreaSnap("a1", "Garage"), AreaSnap("a2", "Kitchen"))


def snap(device=None, entity=None, areas=AREAS):
    return RegistrySnapshot(
        devices=(device,) if device else (),
        entities=(entity,) if entity else (),
        areas=areas,
    )


def ent(**kw):
    return EntitySnap(**{"entity_id": "sensor.x", "device_id": "d1", **kw})


def test_device_user_name_wins():
    s = snap(DeviceSnap("d1", name="Dev", name_by_user="Mine"), ent())
    assert resolve_display(s, "sensor.x", "Prefs", {"sensor.x": "F"}) == DisplayInfo(
        "Mine", None, "device_user"
    )


def test_device_name_beats_preferences():
    s = snap(DeviceSnap("d1", name="Dev"), ent())
    assert resolve_display(s, "sensor.x", "Prefs").name == "Dev"
    assert resolve_display(s, "sensor.x", "Prefs").source == "device"


def test_preferences_beat_friendly_name():
    s = snap(None, ent(device_id=None))
    r = resolve_display(s, "sensor.x", "Prefs", {"sensor.x": "F"})
    assert (r.name, r.source) == ("Prefs", "preferences")


def test_friendly_name_strips_area_prefix():
    s = snap(None, EntitySnap("sensor.x", area_id="a1"))
    r = resolve_display(s, "sensor.x", None, {"sensor.x": "Garage Boiler"})
    assert r == DisplayInfo("Boiler", "Garage", "friendly")


def test_friendly_name_equal_to_area_is_not_emptied():
    s = snap(None, EntitySnap("sensor.x", area_id="a1"))
    r = resolve_display(s, "sensor.x", None, {"sensor.x": "Garage "})
    assert r.name == "Garage"


def test_friendly_name_partial_prefix_kept():
    s = snap(None, EntitySnap("sensor.x", area_id="a1"))
    r = resolve_display(s, "sensor.x", None, {"sensor.x": "Garages Boiler"})
    assert r.name == "Garages Boiler"


def test_unknown_id_falls_back_to_id():
    r = resolve_display(snap(), "sensor.unknown")
    assert r == DisplayInfo("sensor.unknown", None, "fallback")


def test_non_entity_statistic_keeps_only_preferences_name():
    s = snap(DeviceSnap("d1", name="Dev"), ent())
    r = resolve_display(s, "ext:stat", "Prefs", {"ext:stat": "Friendly"})
    assert r == DisplayInfo("Prefs", None, "preferences")
    assert resolve_display(s, "ext:stat", None, {"ext:stat": "F"}).source == "fallback"


def test_entity_area_beats_device_area():
    s = snap(DeviceSnap("d1", name="Dev", area_id="a2"), ent(area_id="a1"))
    assert resolve_display(s, "sensor.x").area_name == "Garage"


def test_device_area_used_without_entity_area():
    s = snap(DeviceSnap("d1", name="Dev", area_id="a2"), ent())
    assert resolve_display(s, "sensor.x").area_name == "Kitchen"


@pytest.mark.parametrize("bad", ["", "  ", "device_3", "Device_12"])
def test_generic_or_empty_names_are_skipped(bad):
    s = snap(DeviceSnap("d1", name=bad, name_by_user=bad), ent())
    r = resolve_display(s, "sensor.x", bad)
    assert r.name == "sensor.x" and r.source == "fallback"


def test_deterministic():
    s = snap(DeviceSnap("d1", name="Dev"), ent())
    assert resolve_display(s, "sensor.x") == resolve_display(s, "sensor.x")


def test_module_has_no_ha_imports():
    tree = ast.parse(Path(module.__file__).read_text())
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        assert not any(n.startswith("homeassistant") for n in names)
