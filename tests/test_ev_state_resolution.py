"""EV connected state from ``ev_state_entity`` (status sensor) with fallback."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.ev.detect import suggest_ev_entities
from custom_components.alpha_ems_manager.ems_runner import read_ev_state

STATUS = "sensor.stub_ev_status"
TRACKER = "device_tracker.stub_router_ev"


def _hass(states: dict[str, str]):
    def get(entity_id):
        if entity_id not in states:
            return None
        return SimpleNamespace(state=states[entity_id], attributes={})

    return SimpleNamespace(states=SimpleNamespace(get=get))


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("disconnected", False),
        ("awaiting_start", True),
        ("ready_to_charge", True),
        ("charging", True),
        ("completed", True),
        ("error", None),
    ],
)
def test_status_words(word, expected):
    s = read_ev_state(_hass({STATUS: word}), {"ev_state_entity": STATUS})
    assert s.connected is expected
    assert s.connected_source == (None if expected is None else "ev_state_entity")


def test_awaiting_authorization_is_connected():
    s = read_ev_state(
        _hass({STATUS: "awaiting_authorization"}), {"ev_state_entity": STATUS}
    )
    assert s.connected is True
    assert s.connected_source == "ev_state_entity"
    assert s.charging_now is False
    assert s.awaiting_authorization is True
    # The charger entity fallback reads the same word.
    s = read_ev_state(
        _hass({TRACKER: "awaiting_authorization"}), {"ev_charger_entity": TRACKER}
    )
    assert s.connected is True and s.awaiting_authorization is True
    # Other words are not awaiting authorization.
    s = read_ev_state(_hass({STATUS: "charging"}), {"ev_state_entity": STATUS})
    assert s.awaiting_authorization is False and s.charging_now is True


def test_awaiting_authorization_plan_reason_is_not_state_unknown():
    from custom_components.alpha_ems_manager.ems.ev.plan_view import decision_reason

    assert decision_reason(False, None, "awaiting_authorization") == (
        "awaiting_authorization",
        "awaiting_authorization",
    )


def test_unknown_status_word_stays_unknown():
    s = read_ev_state(
        _hass({STATUS: "awaiting_something"}), {"ev_state_entity": STATUS}
    )
    assert s.connected is None


def test_error_does_not_fall_back_to_charger():
    opts = {"ev_state_entity": STATUS, "ev_charger_entity": TRACKER}
    s = read_ev_state(_hass({STATUS: "error", TRACKER: "on"}), opts)
    assert s.connected is None


def test_tracker_home_is_unknown():
    s = read_ev_state(_hass({TRACKER: "home"}), {"ev_charger_entity": TRACKER})
    assert s.connected is None
    assert s.connected_source is None


def test_state_entity_wins_over_charger():
    opts = {"ev_state_entity": STATUS, "ev_charger_entity": TRACKER}
    s = read_ev_state(_hass({STATUS: "disconnected", TRACKER: "on"}), opts)
    assert s.connected is False
    assert s.connected_source == "ev_state_entity"


def test_charger_fallback_when_status_unavailable():
    opts = {"ev_state_entity": STATUS, "ev_charger_entity": TRACKER}
    s = read_ev_state(_hass({STATUS: "unavailable", TRACKER: "on"}), opts)
    assert s.connected is True
    assert s.connected_source == "ev_charger_entity"


def test_status_with_tracker_home_is_connected():
    opts = {"ev_state_entity": STATUS, "ev_charger_entity": TRACKER}
    s = read_ev_state(_hass({STATUS: "charging", TRACKER: "home"}), opts)
    assert s.connected is True


def test_device_tracker_never_suggested_for_state_entity():
    states = [
        SimpleNamespace(
            entity_id="device_tracker.ev_status_car",
            attributes={"friendly_name": "EV status car"},
        )
    ]
    assert "ev_state_entity" not in suggest_ev_entities(states)
    assert suggest_ev_entities(states) == {}


def test_no_brand_ids_in_changed_modules():
    import custom_components.alpha_ems_manager.ems.ev.detect as detect

    brands = re.compile(
        r"\b(sensor|binary_sensor|device_tracker|switch|number)\."
        r"\w*(tesla|easee|wallbox|zaptec|myenergi|ocpp|goe)",
        re.I,
    )
    for mod in (ems_runner, detect):
        text = Path(mod.__file__).read_text()
        assert not brands.search(text), mod.__file__


PLUG = "sensor.stub_car_plug"


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("on", True),
        ("plugged_in", True),
        ("off", False),
        ("unplugged", False),
        ("banana", None),
        ("unavailable", None),
    ],
)
def test_plug_words(word, expected):
    opts = {"ev_state_entity": STATUS, "ev_plug_entity": PLUG}
    s = read_ev_state(_hass({STATUS: "charging", PLUG: word}), opts)
    assert s.plug_connected is expected


def test_plug_sensor_never_changes_the_resolved_connected_state():
    base = {"ev_state_entity": STATUS}
    for status in ("charging", "disconnected", "error"):
        without = read_ev_state(_hass({STATUS: status}), base)
        for plug in ("on", "off", "banana"):
            with_plug = read_ev_state(
                _hass({STATUS: status, PLUG: plug}), {**base, "ev_plug_entity": PLUG}
            )
            assert with_plug.connected is without.connected
            assert with_plug.connected_source == without.connected_source
    assert without.plug_connected is None


def test_agreement_cases_equal_the_state_without_a_plug_entity():
    """AC-4: charger and car agree, so the state equals the one without a plug."""
    import dataclasses

    base = {"ev_state_entity": STATUS}
    for status, plug in (
        ("charging", "on"),
        ("awaiting_start", "on"),
        ("disconnected", "off"),
    ):
        without = read_ev_state(_hass({STATUS: status}), base)
        with_plug = read_ev_state(
            _hass({STATUS: status, PLUG: plug}), {**base, "ev_plug_entity": PLUG}
        )
        assert with_plug.connection_disagree is False
        assert dataclasses.replace(
            with_plug, plug_connected=None
        ) == dataclasses.replace(without, plug_connected=None)


def test_disagreement_keeps_the_charger_verdict_and_names_its_source():
    opts = {"ev_state_entity": STATUS, "ev_plug_entity": PLUG}
    s = read_ev_state(_hass({STATUS: "awaiting_start", PLUG: "off"}), opts)
    assert (s.connected, s.connected_source, s.connection_disagree) == (
        True,
        "ev_state_entity",
        True,
    )


def test_unknown_charger_falls_back_to_the_plug_and_both_unknown_is_unknown():
    opts = {"ev_state_entity": STATUS, "ev_plug_entity": PLUG}
    s = read_ev_state(_hass({STATUS: "unavailable", PLUG: "on"}), opts)
    assert (s.connected, s.connected_source) == (True, "ev_plug_entity")
    s = read_ev_state(_hass({STATUS: "unavailable", PLUG: "banana"}), opts)
    assert (s.connected, s.connected_source) == (None, None)
