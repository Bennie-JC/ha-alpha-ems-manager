"""A refused LP charge row shows as hold on the dashboard sensors (#3747, #3748)."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.const import PurchaseClass
from custom_components.alpha_ems_manager.ems.execution.decision import QuarterDecision
from custom_components.alpha_ems_manager.ems.insight.decision_text import (
    MAX_STATE_CHARS,
    DecisionExplanation,
    explain_refused_charge,
)
from custom_components.alpha_ems_manager.ems.insight.explain import REASON_KEYS

START = datetime(2030, 1, 10, tzinfo=UTC)


def _decision(action="hold", pclass=PurchaseClass.PRECAUTIONARY_BLOCKED, refusal=None):
    return QuarterDecision(
        START,
        action,
        0.0,
        str(pclass) if pclass else "x",
        pclass,
        1.0,
        None,
        refusal,
    )


def _explanation() -> DecisionExplanation:
    return DecisionExplanation(
        action="charge",
        text_en="Now: charging.",
        text_nl="Nu: laden.",
        benefit_eur=0.4,
        alternative="hold",
        tariffs_confirmed=True,
        reasons=("charge_cheap_vs_future",),
    )


@pytest.fixture
def wire(monkeypatch):
    def build(decision, row_action="charge", lp_steering=True):
        row = SimpleNamespace(
            action=row_action, battery_kwh=0.1935, grid_export_caused_kwh=0.0
        )
        coordinator = SimpleNamespace(
            lp_plan_view=lambda: object(),
            current_quarter_decision=lambda: decision,
            decision_explanation=_explanation(),
            display_plan_view=lambda: None,
            economic_blocked_reason="execution_unavailable",
            battery_held_at_floor=lambda: False,
            hass=SimpleNamespace(config=SimpleNamespace(language="en")),
        )
        monkeypatch.setattr(sensor_module, "_lp_current_row", lambda *_: row)
        monkeypatch.setattr(
            sensor_module, "_lp_not_steering", lambda _c: not lp_steering
        )
        monkeypatch.setattr(sensor_module, "_blocked_reason", lambda _c: None)
        monkeypatch.setattr(sensor_module, "_modelled_current_action", lambda _c: None)
        monkeypatch.setattr(
            sensor_module, "_executing_view", lambda _c: {"owned": False}
        )
        monkeypatch.setattr(sensor_module, "_self_consume_power_kw", lambda _c: None)
        return coordinator

    return build


@pytest.mark.parametrize(
    ("refusal", "reason"),
    [(None, "precautionary_buy_blocked"), ("purchase_without_reason",) * 2],
)
def test_refused_charge_shows_hold_everywhere(wire, refusal, reason) -> None:
    coordinator = wire(_decision(refusal=refusal))
    assert sensor_module._ng_next_action_value(coordinator) == "hold"
    assert sensor_module._economic_action_value(coordinator) == "idle"
    assert sensor_module._ng_reason_value(coordinator) == reason
    assert sensor_module._ng_reason_value(coordinator) in REASON_KEYS
    eco = sensor_module._economic_action_attributes(coordinator)
    assert eco["execution_blocked_reason"] == reason
    for attrs in (
        eco,
        sensor_module._ng_next_action_attributes(coordinator),
        sensor_module._ng_decision_explanation_attributes(coordinator),
    ):
        assert attrs["lp_row_action"] == "charge"
        assert attrs["planned_top_up_kwh"] == pytest.approx(0.19, abs=1e-9)
    expl = sensor_module._ng_decision_explanation_attributes(coordinator)
    assert expl["action"] == "hold"
    assert expl["reasons"] == []
    assert "holding" in sensor_module._ng_decision_explanation_value(coordinator)


def test_decision_explanation_text_is_human_and_bilingual(wire) -> None:
    coordinator = wire(_decision())
    text = sensor_module._ng_decision_explanation_value(coordinator)
    assert "too small to buy while the reserve is already met" in text
    assert "precautionary_buy_blocked" not in text
    coordinator.hass.config.language = "nl"
    assert "te klein om in te kopen" in (
        sensor_module._ng_decision_explanation_value(coordinator)
    )


@pytest.mark.parametrize(
    "decision",
    [
        _decision(action="charge", pclass=PurchaseClass.FINANCIAL),
        _decision(pclass=PurchaseClass.RESERVE_RECOVERY),
        _decision(pclass=None),
        None,
    ],
)
def test_other_decisions_leave_the_raw_row(wire, decision) -> None:
    coordinator = wire(decision)
    assert sensor_module._refused_charge_decision(coordinator) is None
    assert sensor_module._ng_next_action_value(coordinator) == "charge"
    assert sensor_module._economic_action_value(coordinator) == "charge"
    assert sensor_module._ng_reason_value(coordinator) != "precautionary_buy_blocked"
    assert "lp_row_action" not in sensor_module._ng_next_action_attributes(coordinator)
    assert (
        sensor_module._ng_decision_explanation_attributes(coordinator)["action"]
        == "charge"
    )


def test_non_charge_row_is_not_overridden(wire) -> None:
    coordinator = wire(_decision(), row_action="hold")
    assert sensor_module._refused_charge_decision(coordinator) is None


def test_not_steering_is_not_overridden(wire) -> None:
    coordinator = wire(_decision(), lp_steering=False)
    assert sensor_module._refused_charge_decision(coordinator) is None
    assert sensor_module._ng_reason_value(coordinator) == "lp_not_steering"


def test_explain_refused_charge_unknown_reason_and_cut() -> None:
    found = explain_refused_charge("something_else", tariffs_confirmed=True)
    assert found.action == "hold"
    assert found.benefit_eur is None
    assert found.tariffs_confirmed is True
    assert "the plan is not executed" in found.text_en
    assert "het plan wordt niet uitgevoerd" in found.text_nl
    assert len(found.text_en) <= MAX_STATE_CHARS
    fin = explain_refused_charge("purchase_without_reason")
    assert "buying has no financial reason" in fin.text_en
    assert "inkopen heeft geen financiële reden" in fin.text_nl
