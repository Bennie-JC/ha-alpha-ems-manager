"""The inverter work mode as a live release source (#2947). Synthetic ids."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.ems.outage.const import (
    CONF_OUTAGE_CONFIRM_SECONDS,
    CONF_OUTAGE_DETECT_INVERTER_WORK_MODE,
    CONF_OUTAGE_NUMERIC_UPS_ENABLED,
    DEFAULT_OUTAGE_WORK_MODES,
)
from custom_components.alpha_ems_manager.ems.outage.detection import (
    SourceReading,
    SourceState,
    evaluate_work_mode,
)
from custom_components.alpha_ems_manager.ems.outage.publisher import (
    OutagePublisher,
    numeric_ups_counts,
)

from .test_outage_voltage_step import (
    _prepare,
    _wire_publish,
)

MODE = "sensor.synthetic_work_mode"


def _reading(value) -> SourceReading:
    return SourceReading(value=value, age_s=1.0, available=True, reason="ok")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2", SourceState.BAD),
        ("2.0", SourceState.BAD),
        (2, SourceState.BAD),
        ("ups", SourceState.BAD),
        ("UPS Mode", SourceState.BAD),
        ("ups-mode", SourceState.BAD),
        ("backup", SourceState.BAD),
        ("off_grid", SourceState.BAD),
        ("Off Grid", SourceState.BAD),
        ("eps", SourceState.BAD),
        ("1", SourceState.GOOD),
        ("Online", SourceState.GOOD),
        ("0", SourceState.GOOD),
        ("Wait", SourceState.GOOD),
        ("3", SourceState.GOOD),
        ("Bypass", SourceState.GOOD),
        ("4", SourceState.GOOD),
        ("Fault", SourceState.GOOD),
    ],
)
def test_mapping_with_code_two_on(value, expected) -> None:
    got = evaluate_work_mode(
        _reading(value), DEFAULT_OUTAGE_WORK_MODES, 60.0, numeric_ups_code_enabled=True
    )
    assert got is expected


@pytest.mark.parametrize("value", ["unavailable", "unknown"])
def test_unavailable_and_unknown_are_unknown(value) -> None:
    reading = SourceReading(value=None, age_s=1.0, available=False, reason="x")
    assert evaluate_work_mode(reading, numeric_ups_code_enabled=True) is (
        SourceState.UNKNOWN
    )
    assert evaluate_work_mode(
        _reading(value), DEFAULT_OUTAGE_WORK_MODES, 60.0, numeric_ups_code_enabled=True
    ) is (SourceState.UNKNOWN)


def test_tri_state_toggle() -> None:
    assert numeric_ups_counts({}, True) is True
    assert numeric_ups_counts({CONF_OUTAGE_NUMERIC_UPS_ENABLED: False}, True) is False
    assert numeric_ups_counts({CONF_OUTAGE_NUMERIC_UPS_ENABLED: True}, True) is True


@pytest.mark.parametrize(
    ("toggle", "bad"), [(None, True), (False, False), (True, True)]
)
def test_publisher_applies_toggle_to_code_two(toggle, bad) -> None:
    class _State:
        def __init__(self, state):
            self.state = state
            self.last_reported = self.last_updated = datetime.now(UTC)

    options = {CONF_OUTAGE_DETECT_INVERTER_WORK_MODE: MODE}
    if toggle is not None:
        options[CONF_OUTAGE_NUMERIC_UPS_ENABLED] = toggle
    publisher = OutagePublisher(options)
    outage = publisher.update({MODE: _State("2")}, datetime.now(UTC))
    assert (outage["sources"]["work_mode"] == "bad") is bad


def test_discovered_work_mode_feeds_the_publisher() -> None:
    class _State:
        state = "UPS Mode"
        last_reported = last_updated = datetime.now(UTC)

    publisher = OutagePublisher({}, None, MODE)
    outage = publisher.update({MODE: _State()}, datetime.now(UTC))
    assert outage["sources"]["work_mode"] == "bad"
    assert outage["grid"]["source"] == "work_mode"


# -- live release through the real write path --------------------------------


def _mode_options(coord) -> None:
    coord.entry.options[CONF_OUTAGE_DETECT_INVERTER_WORK_MODE] = MODE
    coord.entry.options.pop("outage_detect_phase_voltages", None)
    coord.entry.options[CONF_OUTAGE_CONFIRM_SECONDS] = 30


def _prepare_mode(hass, calls, monkeypatch):
    fake, coord = _prepare(hass, calls, monkeypatch)
    _mode_options(coord)
    coord._outage_work_mode_unsub = None
    coord._outage_work_mode_entity = None
    coord._outage_work_mode_found = None
    coord._outage_work_mode_found_at = None
    _wire_publish(coord, calls)
    return fake, coord


# -- listener lifecycle ------------------------------------------------------


async def test_listener_cancel_resubscribe_and_single(
    hass: HomeAssistant, monkeypatch
) -> None:
    calls: dict = {}
    _, coord = _prepare_mode(hass, calls, monkeypatch)
    subs: list[list] = []
    real = coord_mod.async_track_state_change_event

    def tracking(h, entities, action):
        unsub = real(h, entities, action)
        handle = {"entities": list(entities), "live": True}
        subs.append(handle)

        def cancel():
            handle["live"] = False
            unsub()

        return cancel

    monkeypatch.setattr(coord_mod, "async_track_state_change_event", tracking)
    coord._resubscribe_outage_work_mode()
    coord._resubscribe_outage_work_mode()  # a reload / repeat: still one
    assert [s["live"] for s in subs] == [True]
    # The effective entity changes: the old handle is cancelled first.
    coord.entry.options[CONF_OUTAGE_DETECT_INVERTER_WORK_MODE] = (
        "sensor.synthetic_other_mode"
    )
    coord._resubscribe_outage_work_mode()
    assert [s["live"] for s in subs] == [False, True]
    assert subs[1]["entities"] == ["sensor.synthetic_other_mode"]
    coord._stop_outage_work_mode_watch()
    assert [s["live"] for s in subs] == [False, False]
    coord._stop_outage_work_mode_watch()
    assert coord._outage_work_mode_entity is None


async def test_discovered_entity_used_when_no_manual(
    hass: HomeAssistant, monkeypatch
) -> None:
    calls: dict = {}
    _, coord = _prepare_mode(hass, calls, monkeypatch)
    coord.entry.options.pop(CONF_OUTAGE_DETECT_INVERTER_WORK_MODE)
    monkeypatch.setattr(coord_mod, "discover_work_mode", lambda h, a: MODE)
    assert coord._effective_work_mode() == (MODE, "discovered")
    coord.entry.options[CONF_OUTAGE_DETECT_INVERTER_WORK_MODE] = (
        "sensor.synthetic_manual"
    )
    assert coord._effective_work_mode() == ("sensor.synthetic_manual", "manual")


async def test_unchanged_state_does_not_run_a_step(
    hass: HomeAssistant, monkeypatch
) -> None:
    calls: dict = {}
    _, coord = _prepare_mode(hass, calls, monkeypatch)
    ran: list = []

    async def step(now):
        ran.append(now)

    coord._async_outage_voltage_update = step
    hass.states.async_set(MODE, "1")
    coord._resubscribe_outage_work_mode()
    hass.states.async_set(MODE, "1", {"x": 1})  # attribute-only change
    await hass.async_block_till_done()
    assert ran == []
    hass.states.async_set(MODE, "2")
    await hass.async_block_till_done()
    assert len(ran) == 1
    assert dt_util.now() is not None
