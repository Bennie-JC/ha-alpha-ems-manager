"""Read-only per-room shadow values while airco planning is off (#4016)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner as r
from custom_components.alpha_ems_manager.ems.execution.room_block import RoomBlockState
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_boiler_plan_diagnostics import _coord, _fresh_tracker  # noqa: F401
from .test_ems_shadow_runner import NOW, _view, no_registry_cache  # noqa: F401

T0 = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
UNITS = ["climate.a", "climate.b", "climate.c"]


class _Hass:
    def __init__(self, states):
        self.values = states
        self.calls = []
        self.states = SimpleNamespace(get=self._get)
        self.services = SimpleNamespace(async_call=self._call)

    def _get(self, eid):
        if eid not in self.values:
            return None
        return SimpleNamespace(state=self.values[eid], attributes={})

    async def _call(self, domain, service, data, blocking=False):
        self.calls.append((domain, service, data))


def _rig(options, states):
    coord = _coord(options)
    hass = _Hass(states)
    coord.hass.states = hass.states
    coord.hass.services = hass.services
    coord.room_block_state = RoomBlockState()
    coord.room_control_store = None
    return coord, hass


LEGACY = {
    "airco_devices": UNITS,
    "airco_indoor_temperature_entity": "sensor.in",
    "airco_outdoor_temperature_entity": "sensor.out",
}
STATES = {"sensor.in": "20.5", "sensor.out": "5.0"}


def _cycle(coord):
    asyncio.run(coord.ems_shadow.async_run(coord, NOW, _view()))
    return coord.ems_shadow._room_shadow


def test_legacy_units_get_one_shadow_entry_each_with_planning_off():
    """AC-1 and AC-4: nothing but reads over a full cycle."""
    opts = {**LEGACY, "airco_planning_enabled": False, "airco_control_enabled": False}
    coord, hass = _rig(opts, STATES)
    shadow = _cycle(coord)
    assert len(shadow) == 3
    assert {s.source for s in shadow} == {"legacy_fallback"}
    assert all(s.start_temp_c == 20.5 for s in shadow)
    assert all(s.reason == "planning_off" and s.planned_kw is None for s in shadow)
    assert all(s.band_min_c is not None and s.band_max_c for s in shadow)
    assert [c for c in hass.calls if c[0] == "climate"] == []
    # AC-5: planning state and LP inputs are untouched.
    assert r.airco_planning_state(coord, opts) == "off"
    assert r.airco_from_options(coord, opts) is None
    assert r.airco_room_inputs(coord, opts) == ()


def test_configured_rooms_report_their_own_band():
    """AC-2."""
    opts = {
        "airco_outdoor_temperature_entity": "sensor.out",
        "rooms": [
            {
                "id": "living",
                "airco_entity": "climate.l",
                "temperature_sensor": "sensor.l",
                "comfort_temperature_c": 22.0,
            }
        ],
    }
    coord = _coord(opts)
    hass = _Hass({"sensor.out": "5", "sensor.l": "19"})
    coord.hass.states = hass.states
    (entry,) = r.airco_room_shadow(coord, opts, now=T0, tz=UTC)
    assert entry.source == "configured" and entry.start_temp_c == 19.0
    assert entry.band_min_c < 22.0 < entry.band_max_c
    assert entry.room_id == "living"


def test_unreadable_temperature_gives_a_blocker_reason_not_an_exception():
    """AC-3."""
    coord, _ = _rig(LEGACY, {"sensor.out": "5.0"})
    shadow = r.airco_room_shadow(coord, LEGACY, now=T0, tz=UTC)
    assert len(shadow) == 3
    assert {s.reason for s in shadow} == {"no_indoor_signal"}
    assert all(s.start_temp_c is None for s in shadow)
    coord, _ = _rig(LEGACY, {"sensor.in": "20"})
    shadow = r.airco_room_shadow(coord, LEGACY, now=T0, tz=UTC)
    assert {s.reason for s in shadow} == {"no_outdoor_signal"}


def test_stage_off_room_is_reported_with_its_stage_and_not_computed():
    """AC-6."""
    opts = {
        "airco_outdoor_temperature_entity": "sensor.out",
        "rooms": [
            {
                "id": "x",
                "airco_entity": "climate.x",
                "temperature_sensor": "sensor.x",
                "stage": "off",
            }
        ],
    }
    coord = _coord(opts)
    coord.hass.states = _Hass({"sensor.out": "5", "sensor.x": "19"}).states
    (entry,) = r.airco_room_shadow(coord, opts, now=T0, tz=UTC)
    assert entry.stage == "off" and entry.reason == "stage_off"
    assert entry.start_temp_c is None and entry.band_min_c is None


def test_shadow_failure_never_raises():
    coord = _coord({})
    coord.ems_shadow._compute_room_shadow(None, T0)
    assert coord.ems_shadow._room_shadow == ()


pytestmark = pytest.mark.usefixtures("confirmed_tariffs", "no_registry_cache")


def _planned_rig(planning_on):
    opts = {
        "airco_planning_enabled": planning_on,
        "airco_outdoor_temperature_entity": "sensor.out",
        "rooms": [
            {"id": "a", "airco_entity": "climate.a", "temperature_sensor": "sensor.a"},
            {"id": "b", "airco_entity": "climate.b", "temperature_sensor": "sensor.b"},
        ],
    }
    coord = _coord(opts)
    coord.hass.states = _Hass(
        {"sensor.out": "5", "sensor.a": "19", "sensor.b": "20"}
    ).states
    inputs = SimpleNamespace(airco_room_ids=("a", "b"))
    plan = SimpleNamespace(loads={"airco": [1.5, 0.0], "airco_2": [0.0, 2.0]})
    outcome = SimpleNamespace(status=r.STATUS_OK, plan=plan)
    runner = r.ShadowRunner()
    runner._compute_room_shadow(coord, T0, inputs, outcome)
    return runner


def test_planned_kw_is_the_executed_load_when_planning_is_on():
    """AC-1: numeric planned_kw per room and the quarter's planned kWh kept."""
    runner = _planned_rig(True)
    by_room = {s.room_id: s for s in runner._room_shadow}
    assert by_room["a"].planned_kw == 1.5 and by_room["b"].planned_kw == 0.0
    assert by_room["a"].reason is None
    assert list(runner._room_planned_kwh["a"].values()) == [0.375]


def test_planned_kw_stays_none_with_planning_off_even_with_a_plan():
    """AC-1: no estimate and no planned quarter while planning is off."""
    runner = _planned_rig(False)
    assert all(s.planned_kw is None for s in runner._room_shadow)
    assert all(s.reason == "planning_off" for s in runner._room_shadow)
    assert runner._room_planned_kwh == {}
