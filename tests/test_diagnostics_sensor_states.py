"""Diagnostics ``sensor_states``: empty sensors classified (all data invented)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.data_provider.reasons import (
    REASON_DESTINATION_EXPLANATION_MISSING,
)
from custom_components.alpha_ems_manager.diagnostics import _sensor_states_block
from custom_components.alpha_ems_manager.sensor_provider import (
    EV_PLAN_KEYS,
    EXPECTED_EMPTY_REASONS,
    UNAVAILABLE_REASONS,
    classify_empty,
)

EV_KEY = sorted(EV_PLAN_KEYS)[0]


def _coord(*, connected=False, stage="live"):
    view = SimpleNamespace(reason="x" if connected else "not_connected")
    return SimpleNamespace(
        ems_shadow=SimpleNamespace(ev_view=view),
        entry=SimpleNamespace(
            entry_id="e1", title="t", data={}, options={"ev_control_stage": stage}
        ),
        config=SimpleNamespace(),
    )


@pytest.mark.parametrize(
    ("key", "code", "expected"),
    [
        ("payback_battery", "insufficient_history", "expected_empty"),
        ("payback_battery", "battery_investment_not_configured", "fault"),
        ("payback_boiler", "no_realised_source", "expected_empty"),
        ("payback_total", "no_investment_configured", "fault"),
        (EV_KEY, "not_connected", "expected_empty"),
        (EV_KEY, "ev_shadow_only", "expected_empty"),
        (EV_KEY, "pattern_unreliable", "expected_empty"),
        (EV_KEY, "not_configured", "expected_empty"),
        ("expected_ev_today", "not_connected", "expected_empty"),
        ("expected_airco_today", "no_airco_history", "expected_empty"),
        ("expected_airco_tomorrow", "insufficient_history", "fault"),
        ("expected_ev_tomorrow", "pattern_unreliable", "expected_empty"),
        ("ng_destination_explanation", "shadow_joint_pending", "expected_empty"),
        ("ng_destination_explanation", "recognition_not_ok", "expected_empty"),
        ("ng_destination_explanation", "no_ev_spec", "expected_empty"),
        (
            "ng_destination_explanation",
            REASON_DESTINATION_EXPLANATION_MISSING,
            "fault",
        ),
        ("ng_destination_explanation", "shadow_joint_failed", "fault"),
        ("expected_boiler", "not_planned", "fault"),
        ("expected_ev_today", "not_planned", "fault"),
        ("some_other_sensor", "insufficient_history", "fault"),
        ("payback_battery", None, "fault"),
    ],
)
def test_mapping_rows(key, code, expected):
    assert classify_empty(_coord(), key, code) == expected


def test_not_planned_on_ev_plan_key_depends_on_connection_and_stage():
    assert classify_empty(_coord(connected=False), EV_KEY, "not_planned") == (
        "expected_empty"
    )
    assert classify_empty(
        _coord(connected=True, stage="shadow"), EV_KEY, "not_planned"
    ) == ("expected_empty")
    assert classify_empty(
        _coord(connected=True, stage="live"), EV_KEY, "not_planned"
    ) == ("fault")


def test_classify_never_raises(monkeypatch):
    from custom_components.alpha_ems_manager import ems_runner

    def boom(_coordinator):
        raise RuntimeError("boom")

    monkeypatch.setattr(ems_runner, "ev_options", boom)
    assert classify_empty(_coord(connected=True), EV_KEY, "not_planned") == "fault"


def test_every_mapped_code_is_in_the_catalogue():
    for codes in EXPECTED_EMPTY_REASONS.values():
        assert codes <= set(UNAVAILABLE_REASONS)


def test_block_with_empty_coordinator_has_matching_counts_and_no_ids():
    block = _sensor_states_block(SimpleNamespace(entry=None))
    entries = block["sensors"]
    assert entries
    counts = block["counts"]
    assert counts["expected_empty"] + counts["fault"] == len(entries)
    for klass in ("expected_empty", "fault"):
        assert counts[klass] == sum(
            e["classification"] == klass for e in entries.values()
        )
    for key, entry in entries.items():
        assert set(entry) == {"reason", "classification"}
        assert "." not in key
    assert _sensor_states_block(None)["counts"]["fault"] >= 0


def test_unavailable_sensor_is_a_fault(monkeypatch):
    from custom_components.alpha_ems_manager import sensor as sensor_module

    desc = SimpleNamespace(
        key="payback_battery",
        available_fn=lambda c: False,
        value_fn=lambda c: None,
        attributes_fn=None,
    )
    monkeypatch.setattr(sensor_module, "SENSORS", (desc,))
    for name in (
        "EV_PLAN_SENSORS",
        "EMERGENCY_RESERVE_SENSORS",
        "STEERING_SENSORS",
        "OUTAGE_SENSORS",
        "EXPECTATION_SENSORS",
        "EXPECTATION_TOTAL_SENSORS",
        "EXPECTATION_EV_DAY_SENSORS",
        "EXPECTATION_AIRCO_SENSORS",
        "FORECAST_ERROR_TREND_SENSORS",
    ):
        monkeypatch.setattr(sensor_module, name, ())
    for name in (
        "EXPECTATION_EV_SENSOR",
        "EXPECTATION_HEATING_COOLING_SENSOR",
        "EXPECTATION_BOILER_SENSOR",
    ):
        monkeypatch.setattr(
            sensor_module,
            name,
            SimpleNamespace(
                key=name,
                available_fn=lambda c: True,
                value_fn=lambda c: 1,
                attributes_fn=None,
            ),
        )
    block = _sensor_states_block(_coord())
    assert block["sensors"] == {
        "payback_battery": {"reason": None, "classification": "fault"}
    }
    assert block["counts"] == {"expected_empty": 0, "fault": 1}
