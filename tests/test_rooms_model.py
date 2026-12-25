"""Room model and reader (pure)."""

import copy
import dataclasses

import pytest

from custom_components.alpha_ems_manager.ems.execution.airco import (
    BASE_SETPOINT_MAX_C,
    BASE_SETPOINT_MIN_C,
)
from custom_components.alpha_ems_manager.ems.execution.rooms import Room, read_rooms


def _full(**kw):
    d = {
        "id": "room_a",
        "name": "Room A",
        "airco_entity": "climate.unit_a",
        "temperature_sensor": "sensor.temp_a",
        "internal_sensor": "sensor.int_a",
        "presence_sensor": "binary_sensor.pres_a",
        "outdoor_sensor": "sensor.out",
        "energy_meter": "sensor.kwh_a",
        "comfort_temperature_c": 22.5,
        "away_temperature_c": 16.0,
        "day_profile": "day_x",
        "night_profile": "night_x",
        "mode": "heat",
        "stage": "active",
    }
    d.update(kw)
    return d


def test_reads_all_fields_in_order():
    opts = {"rooms": [_full(), _full(id="room_b", name="Room B", stage="off")]}
    rooms = read_rooms(opts)
    assert [r.id for r in rooms] == ["room_a", "room_b"]
    a = rooms[0]
    assert (a.name, a.airco_entity, a.temperature_sensor) == (
        "Room A",
        "climate.unit_a",
        "sensor.temp_a",
    )
    assert a.internal_sensor == "sensor.int_a"
    assert a.presence_sensor == "binary_sensor.pres_a"
    assert a.energy_meter == "sensor.kwh_a"
    assert (a.comfort_temperature_c, a.away_temperature_c) == (22.5, 16.0)
    assert (a.day_profile, a.night_profile) == ("day_x", "night_x")
    assert (a.mode, a.stage) == ("heat", "active")
    assert rooms[1].stage == "off"


@pytest.mark.parametrize("empty", [None, [], "x", 5])
def test_fallback_to_airco_devices(empty):
    opts = {
        "rooms": empty,
        "airco_devices": ["climate.u1", "climate.u2"],
        "airco_indoor_temperature_entity": "sensor.house_in",
        "airco_outdoor_temperature_entity": "sensor.house_out",
    }
    rooms = read_rooms(opts)
    assert [r.airco_entity for r in rooms] == ["climate.u1", "climate.u2"]
    assert len({r.id for r in rooms}) == 2
    for r in rooms:
        assert r.stage == "shadow"
        assert r.temperature_sensor == "sensor.house_in"
        assert r.outdoor_sensor == "sensor.house_out"


def test_fallback_single_legacy_device_and_nothing():
    assert [r.airco_entity for r in read_rooms({"airco_device": "climate.u"})] == [
        "climate.u"
    ]
    assert read_rooms({}) == []


def test_invalid_entries_skipped_or_normalised():
    opts = {
        "rooms": [
            "junk",
            {"name": "No airco"},
            _full(stage="bogus", mode="weird"),
            _full(),  # duplicate id
            _full(id="", name="Room A"),  # duplicate by name slug
        ]
    }
    rooms = read_rooms(opts)
    assert len(rooms) == 3
    assert rooms[0].stage == "shadow" and rooms[0].mode == "auto"
    assert len({r.id for r in rooms}) == 3


def test_default_stage_is_shadow():
    (r,) = read_rooms({"rooms": [{"airco_entity": "climate.u"}]})
    assert r.stage == "shadow"
    assert r.name == "climate.u"


def test_only_invalid_rooms_fall_back():
    opts = {"rooms": [{"name": "x"}], "airco_devices": ["climate.u"]}
    assert read_rooms(opts)[0].stage == "shadow"


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        (-5, BASE_SETPOINT_MIN_C),
        (99, BASE_SETPOINT_MAX_C),
        (20, 20.0),
        ("x", None),
        (True, None),
        (float("nan"), None),
    ],
)
def test_temperatures_clamped(given, expected):
    (r,) = read_rooms(
        {
            "rooms": [
                {
                    "airco_entity": "climate.u",
                    "comfort_temperature_c": given,
                    "away_temperature_c": given,
                }
            ]
        }
    )
    if expected is None:
        assert (r.comfort_temperature_c, r.away_temperature_c) == (21.0, 17.0)
    else:
        assert r.comfort_temperature_c == r.away_temperature_c == expected


def test_input_not_mutated_and_room_frozen():
    opts = {"rooms": [_full(stage="bogus")], "airco_devices": ["climate.u"]}
    before = copy.deepcopy(opts)
    (r,) = read_rooms(opts)
    assert opts == before
    with pytest.raises(dataclasses.FrozenInstanceError):
        r.stage = "off"  # type: ignore[misc]
    assert isinstance(r, Room)
