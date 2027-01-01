"""A refused LP charge row shows as hold on the dashboard sensors (#3747, #3748)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.const import PurchaseClass
from custom_components.alpha_ems_manager.ems.execution.decision import (
    QuarterDecision,
    attach_decisions,
    decide_quarter,
)
from custom_components.alpha_ems_manager.ems.execution.purchase_class import (
    PurchaseMarket,
)
from custom_components.alpha_ems_manager.ems.execution.translate import RowSpec
from custom_components.alpha_ems_manager.ems.insight.decision_text import (
    MAX_STATE_CHARS,
    DecisionExplanation,
    explain_refused_charge,
)
from custom_components.alpha_ems_manager.ems.insight.explain import REASON_KEYS

START = datetime(2030, 1, 10, tzinfo=UTC)
END = START + timedelta(minutes=15)
TOP_UP_KWH = 0.1935


def _row(kwh: float, action: str = "charge") -> RowSpec:
    return RowSpec(START, END, action, kwh, kwh, 0.0, 0.0, 0.0)


def _tiny_top_up() -> QuarterDecision:
    """Fixture A: reserve met, top-up below the minimum buy: no ``refusal``."""
    decision = decide_quarter(_row(TOP_UP_KWH), floor_kwh=1.0, soc_kwh=5.0)
    assert decision.refusal is None
    return decision


def _refused_financial() -> QuarterDecision:
    """Fixture B: a big buy without a financial reason: ``refusal`` is set."""
    market = PurchaseMarket(
        import_price=0.30, best_later_price=None, eta_charge=0.95, eta_discharge=0.95
    )
    decision = decide_quarter(_row(1.0), floor_kwh=1.0, soc_kwh=5.0, market=market)
    assert decision.refusal == "purchase_without_reason"
    return decision


def _decision(**changes) -> QuarterDecision:
    return replace(_tiny_top_up(), **changes)


def _explanation() -> DecisionExplanation:
    return DecisionExplanation(
        action="charge",
        text_en="Now: charging.",
        text_nl="Nu: laden.",
        benefit_eur=0.4,
        alternative="hold",
        tariffs_confirmed=True,
        reasons=("charge_cheap_vs_future",),
        chosen_cost_eur=1.5,
        alternative_cost_eur=1.9,
        recovery_mode="auto",
        reserve_level="storm",
        level_source="configured",
        held_at_reserve=True,
    )


@pytest.fixture
def wire(monkeypatch):
    def build(decision, row_action="charge", lp_steering=True, explanation="stored"):
        if explanation == "stored":
            explanation = _explanation()
        row = SimpleNamespace(
            action=row_action, battery_kwh=TOP_UP_KWH, grid_export_caused_kwh=0.0
        )
        coordinator = SimpleNamespace(
            lp_plan_view=lambda: object(),
            current_quarter_decision=lambda: decision,
            decision_explanation=explanation,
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


def _below_minimum() -> QuarterDecision:
    """Fixture C: a recovery run execution treats as target met (held in pass 2)."""
    row = replace(_row(TOP_UP_KWH), recovery=True)
    held = attach_decisions([row], floor_kwh=9.348, soc_kwh=9.2112)[0].decision
    assert held.reason == "below_minimum_delivery"
    return held


REFUSED = [
    pytest.param(_below_minimum, "below_minimum_delivery", id="below_minimum"),
    pytest.param(_tiny_top_up, "precautionary_buy_blocked", id="tiny_top_up"),
    pytest.param(_refused_financial, "purchase_without_reason", id="financial"),
]


@pytest.mark.parametrize(("make", "reason"), REFUSED)
def test_next_action_shows_hold_for_refused_charge(wire, make, reason) -> None:
    coordinator = wire(make())
    assert sensor_module._ng_next_action_value(coordinator) == "hold"
    attrs = sensor_module._ng_next_action_attributes(coordinator)
    assert attrs["lp_row_action"] == "charge"
    assert attrs["planned_top_up_kwh"] == TOP_UP_KWH


@pytest.mark.parametrize(("make", "reason"), REFUSED)
def test_economic_action_idle_for_refused_charge(wire, make, reason) -> None:
    coordinator = wire(make())
    assert sensor_module._economic_action_value(coordinator) == "idle"
    attrs = sensor_module._economic_action_attributes(coordinator)
    assert attrs["execution_blocked_reason"] == reason
    assert attrs["lp_row_action"] == "charge"
    assert attrs["planned_top_up_kwh"] == TOP_UP_KWH


@pytest.mark.parametrize(("make", "reason"), REFUSED)
def test_decision_reason_is_refusal_for_refused_charge(wire, make, reason) -> None:
    coordinator = wire(make())
    assert sensor_module._ng_reason_value(coordinator) == reason
    assert reason in REASON_KEYS


@pytest.mark.parametrize(("make", "reason"), REFUSED)
def test_decision_explanation_holds_for_refused_charge(wire, make, reason) -> None:
    coordinator = wire(make())
    attrs = sensor_module._ng_decision_explanation_attributes(coordinator)
    assert attrs["action"] == "hold"
    assert attrs["reasons"] == []
    assert attrs["benefit_eur"] is None
    assert attrs["lp_row_action"] == "charge"
    assert attrs["planned_top_up_kwh"] == TOP_UP_KWH
    # The reserve facts of the stored explanation survive the override.
    assert attrs["recovery_mode"] == "auto"
    assert attrs["reserve_level"] == "storm"
    assert attrs["level_source"] == "configured"
    assert attrs["held_at_reserve"] is True
    assert attrs["tariffs_confirmed"] is True
    text = sensor_module._ng_decision_explanation_value(coordinator)
    assert "holding" in text
    assert reason not in text


def test_decision_explanation_text_is_human_and_bilingual(wire) -> None:
    coordinator = wire(_tiny_top_up())
    text = sensor_module._ng_decision_explanation_value(coordinator)
    assert "too small to buy while the reserve is already met" in text
    coordinator.hass.config.language = "nl"
    assert "te klein om in te kopen" in (
        sensor_module._ng_decision_explanation_value(coordinator)
    )


def _executed_charge() -> QuarterDecision:
    decision = decide_quarter(_row(1.0), floor_kwh=1.0, soc_kwh=5.0)
    assert decision.action == "charge"
    return decision


NOT_REFUSED = [
    pytest.param(_executed_charge, id="executed_charge"),
    pytest.param(
        lambda: _decision(purchase_class=PurchaseClass.RESERVE_RECOVERY), id="rec"
    ),
    pytest.param(lambda: _decision(purchase_class=None), id="no_class"),
    pytest.param(lambda: None, id="no_decision"),
]


@pytest.mark.parametrize("make", NOT_REFUSED)
def test_other_decisions_leave_the_raw_row(wire, make) -> None:
    stored = _explanation()
    coordinator = wire(make(), explanation=stored)
    assert sensor_module._refused_charge_decision(coordinator) is None
    assert sensor_module._ng_next_action_value(coordinator) == "charge"
    assert sensor_module._economic_action_value(coordinator) == "charge"
    assert sensor_module._ng_reason_value(coordinator) != "precautionary_buy_blocked"
    assert "lp_row_action" not in sensor_module._ng_next_action_attributes(coordinator)
    assert "lp_row_action" not in sensor_module._economic_action_attributes(coordinator)
    assert sensor_module._decision_explanation(coordinator) is stored
    assert "lp_row_action" not in (
        sensor_module._ng_decision_explanation_attributes(coordinator)
    )


def test_missing_stored_explanation_stays_missing(wire) -> None:
    coordinator = wire(_tiny_top_up(), explanation=None)
    assert sensor_module._decision_explanation(coordinator) is None
    assert sensor_module._ng_decision_explanation_value(coordinator) is None


def test_non_charge_row_is_not_overridden(wire) -> None:
    coordinator = wire(_tiny_top_up(), row_action="hold")
    assert sensor_module._refused_charge_decision(coordinator) is None


def test_not_steering_is_not_overridden(wire) -> None:
    coordinator = wire(_tiny_top_up(), lp_steering=False)
    assert sensor_module._refused_charge_decision(coordinator) is None
    assert sensor_module._ng_reason_value(coordinator) == "lp_not_steering"


@pytest.mark.parametrize(
    "reason", ["precautionary_buy_blocked", "purchase_without_reason", "unknown", None]
)
def test_explain_refused_charge_texts_fit_the_state(reason) -> None:
    found = explain_refused_charge(reason, tariffs_confirmed=True)
    assert found.action == "hold"
    assert found.benefit_eur is None
    assert found.tariffs_confirmed is True
    assert 0 < len(found.text_en) <= MAX_STATE_CHARS
    assert 0 < len(found.text_nl) <= MAX_STATE_CHARS
    assert not reason or reason not in found.text_en


def test_explain_refused_charge_phrases() -> None:
    unknown = explain_refused_charge("something_else")
    assert "the plan is not executed" in unknown.text_en
    assert "het plan wordt niet uitgevoerd" in unknown.text_nl
    fin = explain_refused_charge("purchase_without_reason")
    assert "buying has no financial reason" in fin.text_en
    assert "inkopen heeft geen financiële reden" in fin.text_nl


# -- frozen below_reserve hold (#5565) ----------------------------------------


def _below_reserve() -> QuarterDecision:
    """A charge row while the SoC is below the write floor: frozen hold, 0 kW."""
    decision = _frozen_hold("below_reserve")
    assert (decision.action, decision.reason) == ("hold", "below_reserve")
    return decision


def _frozen_hold(reason: str) -> QuarterDecision:
    return _decision(action="hold", power_kw=0.0, reason=reason, purchase_class=None)


@pytest.mark.parametrize("row_kwh", [TOP_UP_KWH, 2.0], ids=["pv_only", "grid_charge"])
def test_below_reserve_hold_wins_on_all_surfaces(wire, row_kwh) -> None:
    coordinator = wire(_below_reserve())
    coordinator_row = sensor_module._lp_current_row(None, None)
    coordinator_row.battery_kwh = row_kwh
    assert sensor_module._economic_action_value(coordinator) == "idle"
    assert sensor_module._ng_next_action_value(coordinator) == "hold"
    assert sensor_module._ng_reason_value(coordinator) == "below_reserve"
    attrs = sensor_module._ng_next_action_attributes(coordinator)
    assert attrs["lp_row_action"] == "charge"
    assert attrs["planned_top_up_kwh"] == row_kwh
    text = sensor_module._ng_decision_explanation_value(coordinator)
    assert "holding" in text
    assert "the battery is below its reserve" in text
    assert "below_reserve" not in text
    assert len(text) <= MAX_STATE_CHARS
    coordinator.hass.config.language = "nl"
    nl = sensor_module._ng_decision_explanation_value(coordinator)
    assert "de batterij zit onder de reserve" in nl
    assert "below_reserve" not in nl
    assert len(nl) <= MAX_STATE_CHARS
    expl = sensor_module._ng_decision_explanation_attributes(coordinator)
    assert expl["action"] == "hold"
    assert expl["planned_top_up_kwh"] == row_kwh


def test_below_reserve_key_is_registered() -> None:
    assert "below_reserve" in REASON_KEYS


def test_below_reserve_without_decision_keeps_the_row(wire) -> None:
    coordinator = wire(None)
    assert sensor_module._ng_next_action_value(coordinator) == "charge"
    assert sensor_module._economic_action_value(coordinator) == "charge"


def test_below_reserve_of_another_quarter_keeps_the_row(wire) -> None:
    """The coordinator hands out the decision of the current quarter only."""
    from custom_components.alpha_ems_manager.coordinator import (
        SOURCE_LP,
        AlphaEmsCoordinator,
    )

    other = replace(_below_reserve(), start=START + timedelta(minutes=15))
    live = SimpleNamespace(
        source=SOURCE_LP, blocked_reason=None, quarter_decisions=(other,)
    )
    holder = SimpleNamespace(ems_live=live)
    now = START + timedelta(minutes=5)
    assert AlphaEmsCoordinator.current_quarter_decision(holder, now) is None
    coordinator = wire(None)
    assert sensor_module._ng_next_action_value(coordinator) == "charge"
    assert sensor_module._economic_action_value(coordinator) == "charge"
    # Same decision in the current quarter is found (and then overrides the row).
    live.quarter_decisions = (replace(other, start=START),)
    found = AlphaEmsCoordinator.current_quarter_decision(holder, now)
    assert found is not None
    assert sensor_module._ng_next_action_value(wire(found)) == "hold"


def test_frozen_charge_decision_keeps_the_row(wire) -> None:
    """Reserve-recovery purchase: the frozen decision is a charge."""
    decision = replace(
        _executed_charge(), purchase_class=PurchaseClass.RESERVE_RECOVERY
    )
    assert decision.action == "charge"
    coordinator = wire(decision)
    assert sensor_module._refused_charge_decision(coordinator) is None
    assert sensor_module._ng_next_action_value(coordinator) == "charge"
    assert sensor_module._economic_action_value(coordinator) == "charge"
    assert sensor_module._ng_reason_value(coordinator) != "below_reserve"


@pytest.mark.parametrize(
    "reason", ["pv_charge_not_steerable", "grid_charging_disabled", "other_hold"]
)
def test_other_frozen_hold_reasons_are_not_overridden(wire, reason) -> None:
    coordinator = wire(_frozen_hold(reason))
    assert sensor_module._refused_charge_decision(coordinator) is None
    assert "lp_row_action" not in sensor_module._ng_next_action_attributes(coordinator)
    assert sensor_module._ng_reason_value(coordinator) != reason or reason == (
        "other_hold"
    )
