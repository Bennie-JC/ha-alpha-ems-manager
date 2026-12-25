"""The expected EV need sensor says ``ev_shadow_only`` while EV runs in shadow."""

from __future__ import annotations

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
