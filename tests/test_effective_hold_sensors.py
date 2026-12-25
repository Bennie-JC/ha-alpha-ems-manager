"""Each ``decision_view`` call site shows the same ``effective_hold``."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.const import HOLD_NOT_EXECUTABLE
from custom_components.alpha_ems_manager.ems.execution.decision import QuarterDecision

T0 = datetime(2027, 1, 5, 2, 0, tzinfo=UTC)


def _coordinator(readback, soc, hold_reason=HOLD_NOT_EXECUTABLE):
    decision = QuarterDecision(
        T0, "hold", 0.0, "plan_hold", None, 0.0, None, hold_reason=hold_reason
    )
    return SimpleNamespace(
        current_quarter_decision=lambda: decision,
        backup_reserve=SimpleNamespace(fresh_readback_pct=lambda: readback),
        read_soc_percent=lambda: soc,
        decision_explanation=None,
    )


@pytest.fixture(autouse=True)
def _stubs(monkeypatch):
    monkeypatch.setattr(sensor_module, "_plan_meta", lambda _c: {})
    monkeypatch.setattr(sensor_module, "_display_only_meta", lambda _c: {})
    monkeypatch.setattr(sensor_module, "_self_consume_power_kw", lambda _c: None)


def _planned(coord):
    return sensor_module._planned_power_attributes(coord)["decision"]


def _explanation(coord, monkeypatch):
    monkeypatch.setattr(
        sensor_module,
        "_decision_explanation",
        lambda _c: SimpleNamespace(
            action="hold",
            benefit_eur=None,
            alternative=None,
            tariffs_confirmed=True,
            reasons=(),
            chosen_cost_eur=None,
            alternative_cost_eur=None,
            text_en="",
            text_nl="",
            recovery_mode="auto",
            reserve_level=None,
            level_source=None,
            held_at_reserve=False,
        ),
    )
    monkeypatch.setattr(sensor_module, "purchase_value_view", lambda _c: {})
    monkeypatch.setattr(sensor_module, "_lp_row_attributes", lambda _c: {})
    monkeypatch.setattr(
        sensor_module, "_gate_attributes", lambda *_a: {}, raising=False
    )
    return sensor_module._ng_decision_explanation_attributes(coord)["decision"]


@pytest.mark.parametrize(
    ("readback", "soc", "expected"),
    [(50.0, 50.0, "hold_by_reserve"), (40.0, 50.0, None), (None, 50.0, None)],
)
def test_planned_power_site(readback, soc, expected):
    assert _planned(_coordinator(readback, soc))["effective_hold"] == expected


@pytest.mark.parametrize(
    ("readback", "soc", "expected"),
    [(50.0, 50.0, "hold_by_reserve"), (40.0, 50.0, None), (None, 50.0, None)],
)
def test_decision_explanation_site(monkeypatch, readback, soc, expected):
    view = _explanation(_coordinator(readback, soc), monkeypatch)
    assert view["effective_hold"] == expected


def test_both_sensor_sites_agree(monkeypatch):
    coord = _coordinator(55.0, 50.0)
    assert (
        _planned(coord)["effective_hold"]
        == _explanation(coord, monkeypatch)["effective_hold"]
        == "hold_by_reserve"
    )
