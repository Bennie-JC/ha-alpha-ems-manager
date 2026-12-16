"""The battery efficiency sensor shows the efficiency the plan applies."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager import sensor_provider
from custom_components.alpha_ems_manager.sensor_provider import unavailable_reason


def _report(**over):
    base = {
        "configured_pct": 90.0,
        "learned_pct": None,
        "gap_pct": None,
        "source": "configured",
        "applied_pct": 90.0,
        "applied_source": "configured",
        "confidence": None,
        "learned_rejected": None,
        "rejected_reason": None,
    }
    base.update(over)
    return base


def _patch(monkeypatch, report) -> None:
    monkeypatch.setattr(sensor_module, "battery_efficiency", lambda c: report)
    monkeypatch.setattr(sensor_provider, "battery_efficiency", lambda c: report)


@pytest.mark.parametrize(
    ("report", "state", "source"),
    [
        (
            _report(
                learned_pct=98.16, learned_rejected=98.16, rejected_reason="at_bound"
            ),
            90.0,
            "configured",
        ),
        (
            _report(learned_pct=93.5, applied_pct=93.5, applied_source="learned"),
            93.5,
            "learned",
        ),
        (
            _report(configured_pct=None, applied_pct=88.0, applied_source="default"),
            88.0,
            "default",
        ),
    ],
)
def test_state_is_the_applied_value_whatever_its_source(
    monkeypatch, report, state, source
) -> None:
    _patch(monkeypatch, report)
    assert sensor_module._battery_efficiency_value(object()) == state
    attrs = sensor_module._battery_efficiency_attributes(object())
    assert attrs["applied_source"] == source
    assert attrs["unavailable_reason"] is None
    assert attrs["unavailable_reason_text"] is None


def test_ac_out_of_range_shows_the_learned_value_as_not_used(monkeypatch) -> None:
    _patch(
        monkeypatch,
        _report(
            learned_pct=96.04, learned_rejected=96.04, rejected_reason="ac_out_of_range"
        ),
    )
    assert sensor_module._battery_efficiency_value(object()) == 90.0
    attrs = sensor_module._battery_efficiency_attributes(object())
    assert attrs["rejected_reason"] == "ac_out_of_range"
    assert attrs["learned_rejected"] == 96.04


def test_rejected_learned_value_stays_in_the_attribute(monkeypatch) -> None:
    _patch(monkeypatch, _report(learned_pct=98.16, learned_rejected=98.16))
    assert sensor_module._battery_efficiency_attributes(object())["learned"] == 98.16


def test_nothing_applied_is_unknown_with_a_reason(monkeypatch) -> None:
    _patch(monkeypatch, _report(applied_pct=None, applied_source=None))
    assert sensor_module._battery_efficiency_value(object()) is None
    attrs = sensor_module._battery_efficiency_attributes(object())
    assert attrs["unavailable_reason"] == "no_learned_efficiency"
    assert attrs["unavailable_reason_text"]


def test_rejected_learned_with_nothing_applied_keeps_its_reason(monkeypatch) -> None:
    _patch(
        monkeypatch,
        _report(learned_pct=98.16, applied_pct=None, applied_source=None),
    )
    attrs = sensor_module._battery_efficiency_attributes(object())
    assert attrs["unavailable_reason"] == "learned_rejected"
    assert (
        unavailable_reason(object(), "battery_efficiency")["code"] == "learned_rejected"
    )
