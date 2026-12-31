"""The expected EV need sensor says ``ev_shadow_only`` while EV runs in shadow."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager import sensor_provider
from tests.test_every_unknown_has_reason import DESCRIPTIONS


def _coordinator(options: dict, view) -> SimpleNamespace:
    return SimpleNamespace(
        entry=SimpleNamespace(entry_id="e1", title="t", data={}, options=options),
        data=None,
        last_update_success=True,
        ems_shadow=SimpleNamespace(ev_view=view),
    )


@pytest.fixture(autouse=True)
def _no_ev_in_live_plan(monkeypatch):
    monkeypatch.setattr(
        sensor_module, "_expectation_day_or_forecast", lambda c, o: None
    )


_NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _fixed_clock(monkeypatch):
    """The plan fixture starts on 2026-12-25: pin "today" to that day."""
    monkeypatch.setattr(sensor_module.dt_util, "now", lambda *a, **k: _NOW)


def _attrs(coordinator) -> dict:
    description = next(d for d in DESCRIPTIONS if d.key == "expected_ev_need")
    assert description.value_fn(coordinator) is None
    return description.attributes_fn(coordinator)


_VIEW = SimpleNamespace(total_kwh=10.0)
_EV = {"ev_charger_entity": "switch.ev"}


@pytest.mark.parametrize("options", [_EV, {**_EV, "ev_control_stage": "shadow"}])
def test_shadow_stage_gives_ev_shadow_only(options):
    attrs = _attrs(_coordinator(options, _VIEW))
    assert attrs["unavailable_reason"] == "ev_shadow_only"
    assert attrs["unavailable_reason_text"]
    assert attrs["shadow_planned_kwh"] == 10.0


def test_live_stage_stays_not_planned():
    attrs = _attrs(_coordinator({**_EV, "ev_control_stage": "live"}, _VIEW))
    assert attrs["unavailable_reason"] == "not_planned"
    assert "shadow_planned_kwh" not in attrs


def test_without_ev_stays_not_configured():
    attrs = _attrs(_coordinator({}, _VIEW))
    assert attrs["unavailable_reason"] == "not_configured"
    assert "shadow_planned_kwh" not in attrs


@pytest.mark.parametrize("view", [None, SimpleNamespace(total_kwh=None)])
def test_shadow_without_view_stays_not_planned(view):
    attrs = _attrs(_coordinator(_EV, view))
    assert attrs["unavailable_reason"] == "not_planned"
    assert "shadow_planned_kwh" not in attrs


def test_broken_view_never_raises():
    class _Bad:
        @property
        def total_kwh(self):
            raise RuntimeError("boom")

    attrs = _attrs(_coordinator(_EV, _Bad()))
    assert attrs["unavailable_reason"] == "not_planned"


def test_state_never_zero_and_no_notification():
    coordinator = _coordinator(_EV, _VIEW)
    description = next(d for d in DESCRIPTIONS if d.key == "expected_ev_need")
    assert description.value_fn(coordinator) is None
    assert not hasattr(coordinator, "hass")


def _view(reason, total=10.0):
    return SimpleNamespace(total_kwh=total, reason=reason, next_start=None)


@pytest.mark.parametrize("total", [10.0, 0.0])
def test_not_connected_beats_shadow_only(total):
    attrs = _attrs(_coordinator(_EV, _view("not_connected", total)))
    assert attrs["unavailable_reason"] == "not_connected"
    assert attrs["unavailable_reason_text"]
    assert "shadow_planned_kwh" not in attrs


def test_connected_with_zero_total_stays_not_planned():
    attrs = _attrs(_coordinator(_EV, _view("waiting", 0.0)))
    assert attrs["unavailable_reason"] == "not_planned"
    assert "shadow_planned_kwh" not in attrs


def test_connected_with_total_gives_shadow_only():
    attrs = _attrs(_coordinator(_EV, _view("waiting", 4.0)))
    assert attrs["unavailable_reason"] == "ev_shadow_only"
    assert attrs["shadow_planned_kwh"] == 4.0


def test_not_connected_without_ev_stays_not_configured():
    attrs = _attrs(_coordinator({}, _view("not_connected")))
    assert attrs["unavailable_reason"] == "not_configured"


def test_reason_constants_agree():
    from custom_components.alpha_ems_manager.data_provider import reasons
    from custom_components.alpha_ems_manager.ems.ev import plan_view

    assert reasons.REASON_NOT_CONNECTED == plan_view.REASON_NOT_CONNECTED
    assert reasons.REASON_NOT_CONNECTED in reasons.REASON_CODES


@pytest.mark.parametrize("key", sorted(sensor_provider.EV_PLAN_KEYS))
@pytest.mark.parametrize("reason", ["not_connected", "waiting", "charging", None])
def test_plan_reason_agrees_with_ev_decision_reason(key, reason):
    view = None if reason is None else _view(reason)
    coordinator = _coordinator(_EV, view)
    decision = sensor_module._ev_decision_reason_value(coordinator)
    plan = sensor_provider._plan_sensor_reason(coordinator, key)
    assert (plan == "not_connected") == (decision == "not_connected")


def test_sensor_provider_does_not_import_sensor():
    import inspect

    source = inspect.getsource(sensor_provider)
    assert "from .sensor import" not in source
    assert "import sensor\n" not in source


# ---- #4139: no car connected -> unknown with reason not_connected ----

_KEYS = (
    "ev_charge_plan",
    "ev_expected_cost",
    "ev_expected_soc_at_departure",
    "expected_ev_need",
    "expected_ev_today",
    "expected_ev_tomorrow",
)
_NOT_CONNECTED = SimpleNamespace(
    reason="not_connected",
    total_kwh=None,
    next_start=None,
    next_kwh=None,
    running_since=None,
    expected_cost_eur=None,
    expected_soc_percent=None,
)


def _plan_coordinator(view) -> SimpleNamespace:
    coordinator = _coordinator(_EV, view)
    start = datetime(2026, 12, 25, 0, 0, tzinfo=UTC)
    coordinator.ems_shadow._ev_plan = (start, (3.0,) * 96)
    coordinator.store = SimpleNamespace(days={})
    return coordinator


def _description(key):
    return next(d for d in DESCRIPTIONS if d.key == key)


@pytest.mark.parametrize("key", _KEYS)
def test_not_connected_view_gives_unknown_with_reason(key):
    coordinator = _plan_coordinator(_NOT_CONNECTED)
    description = _description(key)
    assert description.value_fn(coordinator) is None
    day_sensor = key in ("expected_ev_today", "expected_ev_tomorrow")
    expected = "too_few_sessions" if day_sensor else "not_connected"
    assert sensor_provider.unavailable_reason(coordinator, key)["code"] == expected
    attrs = description.attributes_fn(coordinator)
    assert attrs["unavailable_reason"] == expected
    assert "source" not in attrs
    assert attrs["applicable"] is False
    assert attrs["not_applicable_reason"] == "ev_not_connected"


@pytest.mark.parametrize(
    "key",
    ["ev_charge_plan", "ev_expected_cost", "ev_expected_soc_at_departure"],
)
def test_plan_sensors_without_a_view_are_unknown(key):
    coordinator = _plan_coordinator(None)
    assert _description(key).value_fn(coordinator) is None
    assert sensor_provider.unavailable_reason(coordinator, key)["code"] == (
        "not_planned"
    )


def test_connected_car_keeps_the_plan_value_and_reason():
    coordinator = _plan_coordinator(SimpleNamespace(reason="planned", total_kwh=10.0))
    today = _description("expected_ev_today")
    assert today.value_fn(coordinator) is not None
    assert today.attributes_fn(coordinator).get("unavailable_reason") is None
    for key in ("expected_ev_today", "expected_ev_tomorrow"):
        attrs = _description(key).attributes_fn(coordinator)
        assert attrs.get("applicable", True) is True
        assert "not_applicable_reason" not in attrs
    for key in ("expected_ev_today", "expected_ev_tomorrow"):
        assert sensor_provider.unavailable_reason(coordinator, key)["code"] == (
            "pattern_unreliable"
        )


def test_without_ev_the_reason_stays_not_configured():
    coordinator = _plan_coordinator(_NOT_CONNECTED)
    coordinator.entry.options = {}
    attrs = _description("expected_ev_need").attributes_fn(coordinator)
    assert attrs["unavailable_reason"] == "not_configured"
    assert "applicable" not in attrs


@pytest.mark.parametrize("key", ["ev_charge_plan", "expected_ev_need"])
def test_unknown_for_another_reason_is_not_marked_not_applicable(key):
    attrs = _description(key).attributes_fn(_plan_coordinator(None))
    assert attrs["unavailable_reason"] == "not_planned"
    assert "applicable" not in attrs


@pytest.mark.parametrize("offset", [0, 1])
def test_total_consumption_input_ignores_the_not_connected_view(offset):
    held = sensor_module._ev_expectation(_plan_coordinator(None), offset)
    same = sensor_module._ev_expectation(_plan_coordinator(_NOT_CONNECTED), offset)
    assert held == same
    assert offset == 1 or held.kwh > 0


@pytest.mark.parametrize(
    "key",
    [
        "ev_charge_plan",
        "ev_expected_cost",
        "ev_expected_soc_at_departure",
        "expected_ev_need",
    ],
)
def test_connected_plan_sensors_carry_no_not_applicable_attributes(key):
    view = SimpleNamespace(
        reason="planned",
        total_kwh=0.0,
        next_start=None,
        next_kwh=None,
        running_since=None,
        expected_cost_eur=None,
        expected_soc_percent=None,
    )
    attrs = _description(key).attributes_fn(_plan_coordinator(view))
    assert attrs["unavailable_reason"] == "not_planned"
    assert "applicable" not in attrs
    assert "not_applicable_reason" not in attrs


# ---- #4997: not connected / charger no data instead of a bare unknown ----

_NO_DATA = SimpleNamespace(
    reason="input_problem",
    total_kwh=None,
    next_start=None,
    next_kwh=None,
    running_since=None,
    expected_cost_eur=None,
    expected_soc_percent=None,
)


def _with_language(coordinator, language):
    coordinator.hass = SimpleNamespace(config=SimpleNamespace(language=language))
    return coordinator


@pytest.mark.parametrize("key", _KEYS)
def test_not_connected_sets_status_and_text(key):
    attrs = _description(key).attributes_fn(_plan_coordinator(_NOT_CONNECTED))
    assert attrs["status"] == "not_connected"
    assert attrs["status_text"] == "Not connected"
    nl = _with_language(_plan_coordinator(_NOT_CONNECTED), "nl")
    assert _description(key).attributes_fn(nl)["status_text"] == "Niet aangesloten"


@pytest.mark.parametrize(
    "key",
    ["ev_charge_plan", "ev_expected_cost", "ev_expected_soc_at_departure"],
)
def test_input_problem_gives_charger_no_data(key):
    coordinator = _plan_coordinator(_NO_DATA)
    assert sensor_provider.unavailable_reason(coordinator, key)["code"] == (
        "charger_no_data"
    )
    attrs = _description(key).attributes_fn(coordinator)
    assert attrs["unavailable_reason"] == "charger_no_data"
    assert attrs["status"] == "no_data"
    assert attrs["status_text"] == "Charger delivers no data"
    assert "applicable" not in attrs
    assert sensor_provider.classify_empty(coordinator, key, "charger_no_data") == (
        "fault"
    )
    assert sensor_provider.classify_empty(coordinator, key, "not_connected") == (
        "expected_empty"
    )


@pytest.mark.parametrize("key", ["ev_charge_plan", "ev_expected_cost"])
def test_without_a_view_the_existing_reason_stays(key):
    coordinator = _plan_coordinator(None)
    attrs = _description(key).attributes_fn(coordinator)
    assert attrs["unavailable_reason"] == "not_planned"
    assert "status" not in attrs
    assert "status_text" not in attrs


@pytest.mark.parametrize(
    ("view", "state"),
    [
        (_NOT_CONNECTED, "not_connected"),
        (_NO_DATA, "no_data"),
        (SimpleNamespace(reason="planned", total_kwh=10.0), "connected"),
        (None, None),
    ],
)
def test_connection_status_sensor(view, state):
    coordinator = _plan_coordinator(view)
    description = _description("ev_connection_status")
    assert description.value_fn(coordinator) == state
    attrs = description.attributes_fn(coordinator)
    if state is None:
        assert attrs["unavailable_reason"] == "not_planned"


def test_connection_status_nl_text_and_state_translation():
    import json
    from pathlib import Path

    coordinator = _with_language(_plan_coordinator(_NOT_CONNECTED), "nl")
    attrs = _description("ev_connection_status").attributes_fn(coordinator)
    assert attrs["status_text"] == "Niet aangesloten"
    nl = json.loads(
        Path("custom_components/alpha_ems_manager/translations/nl.json").read_text()
    )
    states = nl["entity"]["sensor"]["ev_connection_status"]["state"]
    assert states["not_connected"] == "Niet aangesloten"


def test_connected_car_has_no_status_attributes():
    coordinator = _plan_coordinator(SimpleNamespace(reason="planned", total_kwh=10.0))
    for key in ("expected_ev_today", "expected_ev_tomorrow"):
        attrs = _description(key).attributes_fn(coordinator)
        assert "status" not in attrs
        assert "status_text" not in attrs
        assert "applicable" not in attrs


def test_destination_explanation_shows_not_connected_as_state():
    from custom_components.alpha_ems_manager.sensor import DESTINATION_SENSOR

    coordinator = _plan_coordinator(_NOT_CONNECTED)
    assert DESTINATION_SENSOR.value_fn(coordinator) == "Not connected"
    nl = _with_language(_plan_coordinator(_NOT_CONNECTED), "nl")
    assert DESTINATION_SENSOR.value_fn(nl) == "Niet aangesloten"
    attrs = DESTINATION_SENSOR.attributes_fn(nl)
    assert attrs["status"] == "not_connected"


_CONNECTED = SimpleNamespace(
    reason="planned",
    total_kwh=10.0,
    next_start=datetime(2026, 12, 25, 22, 0, tzinfo=UTC),
    next_kwh=4.0,
    running_since=None,
    expected_cost_eur=1.5,
    expected_soc_percent=80.0,
)


@pytest.mark.parametrize("key", _KEYS)
def test_connected_car_attributes_have_exactly_the_pre_change_keys(key):
    """AC-4: with a car connected no new attribute key appears on any EV sensor."""
    coordinator = _plan_coordinator(_CONNECTED)
    description = _description(key)
    attrs = description.attributes_fn(coordinator)
    pre_change = {
        "ev_charge_plan": {
            "last_session",
            "next_start",
            "next_kwh",
            "planned_total_kwh",
            "running_since",
            "unavailable_reason",
            "unavailable_reason_text",
        },
        "ev_expected_cost": {"unavailable_reason", "unavailable_reason_text"},
        "ev_expected_soc_at_departure": {
            "unavailable_reason",
            "unavailable_reason_text",
        },
    }.get(key)
    if pre_change is not None:
        assert set(attrs) == pre_change
    assert not {"status", "status_text", "applicable"} & set(attrs)
    if key in ("ev_charge_plan", "ev_expected_cost", "ev_expected_soc_at_departure"):
        assert attrs.get("unavailable_reason") is None
    else:  # an empty value here is not about the connection
        assert attrs.get("unavailable_reason") != "not_connected"


@pytest.mark.parametrize("key", _KEYS)
def test_connected_car_values_and_attributes_equal_before_and_after(key, monkeypatch):
    """AC-4: the pre-change path (status marking off) equals the current one."""
    description = _description(key)
    after_value = description.value_fn(_plan_coordinator(_CONNECTED))
    after_attrs = description.attributes_fn(_plan_coordinator(_CONNECTED))
    monkeypatch.setattr(sensor_module, "_mark_ev_status", lambda *a, **k: None)
    before_value = description.value_fn(_plan_coordinator(_CONNECTED))
    before_attrs = description.attributes_fn(_plan_coordinator(_CONNECTED))
    assert after_value == before_value
    assert after_attrs == before_attrs
