"""Manual airco changes become room blocks from the HA state (#3934)."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.const import (
    CONF_ROOM_OVERRIDE_MINUTES,
    DEFAULT_ROOM_OVERRIDE_MINUTES,
)
from custom_components.alpha_ems_manager.ems.execution.room_block import (
    RoomBlockState,
    block_reason,
    clear,
    from_payload,
    to_payload,
)
from custom_components.alpha_ems_manager.ems.execution.room_observer import (
    VERDICT_NONE,
    VERDICT_OFF,
    VERDICT_OVERRIDE,
    RoomObservation,
    RoomWritten,
    apply_verdict,
    detect_manual_change,
    observation_from_state,
    override_duration,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_boiler_plan_diagnostics import _coord, _fresh_tracker  # noqa: F401
from .test_ems_shadow_runner import NOW, _view, no_registry_cache  # noqa: F401

UNIT = "climate.living"
HEAT_21 = RoomObservation("heat", 21.0)


def _obs(mode, temp):
    return RoomObservation(mode, temp)


# --- pure detector ----------------------------------------------------------


@pytest.mark.parametrize(
    ("prev", "now", "written", "verdict"),
    [
        # AC-1: a setpoint change nobody wrote
        (HEAT_21, _obs("heat", 23.0), None, VERDICT_OVERRIDE),
        (HEAT_21, _obs("heat", 23.0), RoomWritten("heat", 21.0), VERDICT_OVERRIDE),
        (HEAT_21, _obs("heat", 21.1), None, VERDICT_NONE),  # within tolerance
        # a mode change other than off is an override
        (HEAT_21, _obs("cool", 21.0), None, VERDICT_OVERRIDE),
        # AC-2: switched off by hand
        (HEAT_21, _obs("off", 21.0), None, VERDICT_OFF),
        (HEAT_21, _obs("off", 17.0), RoomWritten("heat", 17.0), VERDICT_OFF),
        # off while it was already off is no new change
        (_obs("off", 21.0), _obs("off", 21.0), None, VERDICT_NONE),
        # AC-4: what the EMS wrote is not manual
        (HEAT_21, _obs("heat", 23.0), RoomWritten("heat", 23.0), VERDICT_NONE),
        (HEAT_21, _obs("cool", 23.0), RoomWritten("cool", 23.0), VERDICT_NONE),
        # an "off" write sets only the base setpoint and leaves hvac_mode alone
        (HEAT_21, _obs("heat", 18.0), RoomWritten("off", 18.0), VERDICT_NONE),
        (HEAT_21, _obs("off", 21.0), RoomWritten("off", 21.0), VERDICT_OFF),
        # no earlier observation: nothing to compare with
        (None, _obs("off", 23.0), None, VERDICT_NONE),
    ],
)
def test_detector_table(prev, now, written, verdict):
    assert detect_manual_change(prev, now, written) == verdict


@pytest.mark.parametrize(
    ("prev", "now"),
    [
        (HEAT_21, _obs(None, None)),  # AC-3: unavailable or unknown state
        (HEAT_21, _obs(None, 25.0)),
        (HEAT_21, _obs("heat", None)),  # temperature attribute missing
        (_obs("heat", None), _obs("heat", 25.0)),
        (_obs(None, None), _obs("off", 21.0)),  # earlier state unreadable
    ],
)
def test_unreadable_states_are_never_a_change(prev, now):
    """AC-3 (pure part)."""
    assert detect_manual_change(prev, now, None) == VERDICT_NONE


@pytest.mark.parametrize("raw", ["unavailable", "unknown", "", None])
def test_unreadable_ha_states_read_as_none(raw):
    """AC-3: unavailable, unknown or a missing state."""
    state = SimpleNamespace(state=raw, attributes={"temperature": 23.0})
    assert observation_from_state(state) == RoomObservation()
    assert observation_from_state(None) == RoomObservation()


@pytest.mark.parametrize("temp", [None, "unknown", "nan", True, float("inf"), "x"])
def test_unreadable_temperature_attribute_reads_as_none(temp):
    state = SimpleNamespace(state="heat", attributes={"temperature": temp})
    assert observation_from_state(state) == RoomObservation("heat", None)


def test_ha_state_reads_mode_and_temperature():
    state = SimpleNamespace(state="Heat", attributes={"temperature": "22.5"})
    assert observation_from_state(state) == RoomObservation("heat", 22.5)


def test_apply_verdict_override_off_and_none():
    base = RoomBlockState()
    dur = timedelta(minutes=90)
    over = apply_verdict(base, "r", VERDICT_OVERRIDE, NOW, dur)
    assert block_reason(over, "r", NOW + timedelta(minutes=89)) == "override"
    assert block_reason(over, "r", NOW + dur) is None
    off = apply_verdict(base, "r", VERDICT_OFF, NOW, dur)
    assert block_reason(off, "r", NOW + timedelta(days=30)) == "permanent_off"
    assert apply_verdict(off, "r", VERDICT_OFF, NOW, dur) is off
    assert apply_verdict(base, "r", VERDICT_NONE, NOW, dur) is base


@pytest.mark.parametrize(
    "raw", [None, "", "abc", True, 0, -5, float("nan"), 99999, [1]]
)
def test_duration_falls_back_to_the_default(raw):
    assert override_duration(raw) == timedelta(minutes=DEFAULT_ROOM_OVERRIDE_MINUTES)


def test_duration_uses_a_valid_option():
    assert override_duration(45) == timedelta(minutes=45)
    assert override_duration(30.0) == timedelta(minutes=30)


# --- through the real runner (async_run) ------------------------------------

pytestmark = pytest.mark.usefixtures("confirmed_tariffs", "no_registry_cache")


class _Store:
    def __init__(self):
        self.saved = []

    async def async_save(self, state):
        self.saved.append(state)


class _Hass:
    """Fake HA: the climate state is settable, service calls are recorded."""

    def __init__(self):
        self.climate = None
        self.calls = []
        self.states = SimpleNamespace(get=self._get)
        self.services = SimpleNamespace(async_call=self._call)

    def _get(self, eid):
        return self.climate if eid == UNIT else None

    async def _call(self, domain, service, data, blocking=False):
        self.calls.append(data)


def _set(hass, mode, temp):
    attrs = {} if temp is None else {"temperature": temp}
    hass.climate = SimpleNamespace(state=mode, attributes=attrs)


def _rig(minutes=None, stage="shadow"):
    options = {
        "airco_control_enabled": True,
        "airco_devices": [UNIT],
        "rooms": [{"id": "living", "airco_entity": UNIT, "stage": stage}],
    }
    if minutes is not None:
        options[CONF_ROOM_OVERRIDE_MINUTES] = minutes
    coord = _coord(options)
    hass = _Hass()
    coord.hass.states = hass.states
    coord.hass.services = hass.services
    coord.room_block_state = RoomBlockState()
    coord.room_control_store = _Store()
    coord.control_mode = "active" if stage == "active" else "shadow"
    return coord, hass


def _tick(coord, minutes=0):
    now = NOW + timedelta(minutes=minutes)
    asyncio.run(coord.ems_shadow.async_run(coord, now, _view()))
    return now


def _reason(coord, now):
    return block_reason(coord.room_block_state, "living", now)


def test_manual_setpoint_change_creates_an_override_of_the_configured_duration():
    """AC-1 through async_run, with a non-default duration of 45 minutes."""
    coord, hass = _rig(minutes=45)
    _set(hass, "heat", 21.0)
    _tick(coord)
    _set(hass, "heat", 24.0)
    now = _tick(coord, 1)
    until = coord.room_block_state.rooms["living"].override_until
    assert until == now + timedelta(minutes=45)
    assert _reason(coord, now + timedelta(minutes=44)) == "override"
    assert _reason(coord, now + timedelta(minutes=45)) is None
    assert coord.room_control_store.saved == [coord.room_block_state]
    assert hass.calls == []  # shadow: nothing is ever written


def test_default_duration_applies_without_the_option_or_with_a_stored_none():
    for minutes in (None, 0):
        coord, hass = _rig(minutes=minutes)
        if minutes is None:
            coord.entry.options[CONF_ROOM_OVERRIDE_MINUTES] = None
        _set(hass, "heat", 21.0)
        _tick(coord)
        _set(hass, "heat", 24.0)
        now = _tick(coord, 1)
        until = coord.room_block_state.rooms["living"].override_until
        assert until == now + timedelta(minutes=DEFAULT_ROOM_OVERRIDE_MINUTES)


def test_manual_power_off_creates_a_permanent_block_only_the_owner_lifts():
    """AC-2 through async_run."""
    coord, hass = _rig()
    _set(hass, "heat", 21.0)
    _tick(coord)
    _set(hass, "off", 21.0)
    now = _tick(coord, 1)
    assert _reason(coord, now + timedelta(days=60)) == "permanent_off"
    assert from_payload(to_payload(coord.room_block_state)) == coord.room_block_state
    # The airco coming back on by itself does not lift it.
    _set(hass, "heat", 21.0)
    now = _tick(coord, 2)
    assert _reason(coord, now) == "permanent_off"
    # The owner's lift (the P-1953 switch path) does.
    assert (
        _reason(
            SimpleNamespace(room_block_state=clear(coord.room_block_state, "living")),
            now,
        )
        is None
    )


@pytest.mark.parametrize(
    "bad", [("unavailable", 25.0), ("unknown", None), ("heat", None), (None, None)]
)
def test_unreadable_states_create_no_override_or_block(bad):
    """AC-3 through async_run: also after the unit recovers unchanged."""
    coord, hass = _rig()
    _set(hass, "heat", 21.0)
    _tick(coord)
    _set(hass, *bad) if bad[0] else setattr(hass, "climate", None)
    now = _tick(coord, 1)
    _set(hass, "heat", 21.0)
    now = _tick(coord, 2)
    assert _reason(coord, now) is None
    assert coord.room_control_store.saved == []


def test_ems_written_change_is_not_manual_and_a_later_manual_one_is():
    """AC-4 through async_run: the EMS write, then a real manual change."""
    coord, hass = _rig(stage="active")
    _set(hass, "heat", 21.0)
    _tick(coord)
    runner = coord.ems_shadow
    unit = runner.airco_units.setdefault(
        UNIT, runner.airco_units.get(UNIT) or type(runner.airco_write)()
    )
    unit.last_written = ("heat", 23.0)
    unit.last_written_at = NOW
    _set(hass, "heat", 23.0)  # the unit now reports the EMS's own write
    now = _tick(coord, 1)
    assert _reason(coord, now) is None
    _set(hass, "heat", 19.0)
    now = _tick(coord, 2)
    assert _reason(coord, now) == "override"


def _write_cycle(coord, now):
    """The real airco write path with a heating plan for this quarter."""
    airco = SimpleNamespace(
        t_out_c=(5.0, 5.0), start_temp_c=21.0, heat_below_c=15.0, cool_above_c=22.0
    )
    outcome = SimpleNamespace(
        status="ok", plan=SimpleNamespace(loads={"airco": [2.0, 2.0]})
    )
    inputs = SimpleNamespace(airco=airco)
    asyncio.run(coord.ems_shadow._write_airco(coord, now, inputs, outcome))


def test_while_a_block_holds_no_write_decision_turns_the_airco_on():
    """AC-5: observe a manual off, then the gate refuses every write."""
    coord, hass = _rig(stage="active")
    _set(hass, "heat", 21.0)
    asyncio.run(coord.ems_shadow._observe_rooms(coord, NOW))
    _set(hass, "off", 21.0)
    later = NOW + timedelta(minutes=1)
    asyncio.run(coord.ems_shadow._observe_rooms(coord, later))
    assert _reason(coord, later) == "permanent_off"
    for step in range(2, 8):
        _write_cycle(coord, NOW + timedelta(minutes=step))
    assert hass.calls == []
    # Control: the owner lifts the block and the same cycle writes.
    coord.room_block_state = clear(coord.room_block_state, "living")
    _write_cycle(coord, NOW + timedelta(minutes=9))
    assert [c.get("hvac_mode") for c in hass.calls] == ["heat"]


def test_stage_off_rooms_are_not_observed():
    coord, hass = _rig(stage="off")
    _set(hass, "heat", 21.0)
    _tick(coord)
    _set(hass, "off", 21.0)
    now = _tick(coord, 1)
    assert _reason(coord, now) is None


def test_a_failing_save_keeps_the_block_in_memory():
    coord, hass = _rig()

    async def boom(state):
        raise OSError("disk")

    coord.room_control_store.async_save = boom
    _set(hass, "heat", 21.0)
    _tick(coord)
    _set(hass, "off", 21.0)
    now = _tick(coord, 1)
    assert _reason(coord, now) == "permanent_off"
