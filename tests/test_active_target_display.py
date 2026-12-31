"""An active execution target replaces the LP quarter row on the display (#5186).

Display only. A fake coordinator whose ``data["control"]["execution"]`` mirrors
the monitoring facts (net_export, running, 3.9 kW) drives the real sensor
functions for planned power, next action and decision explanation.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import sensor as s
from custom_components.alpha_ems_manager.const import (
    EXECUTION_STATE_PREPARED,
    EXECUTION_STATE_RUNNING,
    EXECUTION_STATES,
)
from custom_components.alpha_ems_manager.ems.execution.decision import (
    QuarterDecision,
)
from custom_components.alpha_ems_manager.ems.insight.decision_text import (
    DecisionExplanation,
)

T0 = datetime(2026, 12, 30, 15, 45, tzinfo=UTC)
T1 = datetime(2026, 12, 30, 16, 0, tzinfo=UTC)
_NEW_KEYS = {"display_source", "target_intent", "target_power_kw"}


def _decision() -> QuarterDecision:
    return QuarterDecision(
        start=T0,
        action="self_consume",
        power_kw=0.0,
        reason="lp_self_consume",
        purchase_class=None,
        floor_kwh=1.0,
        plan_id="p1",
    )


def _explanation() -> DecisionExplanation:
    return DecisionExplanation(
        action="self_consume",
        text_en="Now: the battery covers the house.",
        text_nl="Nu: de batterij dekt het huis.",
        benefit_eur=None,
        alternative="hold",
        tariffs_confirmed=True,
        reasons=(),
    )


def _report(state, intent="net_export", *, admitted=True, applied=-3.9):
    report: dict = {
        "state": state,
        "quarter": {"intent": intent, "quarter_start": T0.isoformat()},
        "power": {"applied_kw": applied},
        "admitted_plan": {},
    }
    if admitted:
        report["admitted_plan"] = {
            "intent": intent,
            "rows": [
                {
                    "start": T0.isoformat(),
                    "end": T1.isoformat(),
                    "battery_kwh": 0.975,
                    "executable": True,
                }
            ],
        }
    return report


def _coord(report, monkeypatch=None):
    data = {"control": {"execution": report}} if report is not None else {}
    decision = _decision()
    return SimpleNamespace(
        data=data,
        current_quarter_decision=lambda: decision,
        decision_explanation=_explanation(),
        lp_plan_view=lambda: object(),
        backup_reserve=SimpleNamespace(fresh_readback_pct=lambda: None),
        read_soc_percent=lambda: 88.0,
        battery_plan=None,
        hass=SimpleNamespace(config=SimpleNamespace(language="en")),
    )


@pytest.fixture(autouse=True)
def _stubs(monkeypatch):
    monkeypatch.setattr(s, "_plan_meta", lambda _c: {})
    monkeypatch.setattr(s, "_display_only_meta", lambda _c: {})
    monkeypatch.setattr(s, "_self_consume_power_kw", lambda _c: None)
    monkeypatch.setattr(
        s, "_decision_display", lambda _c, _d: {"action": "self_consume"}
    )
    monkeypatch.setattr(
        s, "_lp_current_row", lambda *_: SimpleNamespace(action="self_consume")
    )
    monkeypatch.setattr(s, "_lp_not_steering", lambda _c: False)
    monkeypatch.setattr(s, "_modelled_display_action", lambda _c: None)
    monkeypatch.setattr(s, "_refused_charge_decision", lambda _c: None)
    monkeypatch.setattr(s, "_hold_not_executed_now", lambda _c: None)
    monkeypatch.setattr(s, "_held_overrides", lambda _c, _a: False)
    monkeypatch.setattr(s, "_reserve_held", lambda _c: None)
    monkeypatch.setattr(s, "_recovery_marker", lambda _c: None)
    monkeypatch.setattr(s, "_recovery_reason", lambda _c: None)


def test_ac1_running_export_shows_negative_target_power() -> None:
    c = _coord(_report(EXECUTION_STATE_RUNNING))
    assert s._planned_power_value(c) == -3.9


def test_ac2_prepared_applied_kw_sign_and_lp_fallback() -> None:
    # Dispatch surface: export is positive, charge negative; plan: the reverse.
    c = _coord(_report(EXECUTION_STATE_PREPARED, admitted=False, applied=3.9))
    assert s._planned_power_value(c) == -3.9
    c = _coord(
        _report(EXECUTION_STATE_PREPARED, "grid_charge", admitted=False, applied=-2.5)
    )
    assert s._planned_power_value(c) == 2.5
    # Neither an admitted row nor a usable applied_kw: the LP value stays.
    for applied in (None, 0.0):
        c = _coord(_report(EXECUTION_STATE_PREPARED, admitted=False, applied=applied))
        assert s._planned_power_value(c) == 0.0
        assert not _NEW_KEYS & s._planned_power_attributes(c).keys() or (
            s._planned_power_attributes(c)["target_power_kw"] is None
        )


def test_ac3_lp_keys_unchanged_and_target_keys_added() -> None:
    active = s._planned_power_attributes(_coord(_report(EXECUTION_STATE_RUNNING)))
    idle = s._planned_power_attributes(_coord(_report("idle")))
    assert active["display_source"] == "execution_target"
    assert active["target_intent"] == "net_export"
    assert active["target_power_kw"] == -3.9
    assert active["planned_power_kw"] == 0.0
    # The idle report still has an admitted row that differs from the LP value.
    assert idle.pop("display_source") == "admitted_plan"
    assert {k: v for k, v in active.items() if k not in _NEW_KEYS} == idle


def test_ac4_next_action_follows_target() -> None:
    c = _coord(_report(EXECUTION_STATE_RUNNING))
    assert s._ng_next_action_value(c) == "export"
    c = _coord(_report(EXECUTION_STATE_PREPARED, "grid_charge"))
    assert s._ng_next_action_value(c) == "charge"


def test_ac5_explanation_names_direction_power_and_precedence() -> None:
    c = _coord(_report(EXECUTION_STATE_RUNNING))
    found = s._decision_explanation(c)
    assert "exporting" in found.text_en and "3.9 kW" in found.text_en
    assert "takes precedence over the LP quarter row" in found.text_en
    assert "exporteert" in found.text_nl and "3,9 kW" in found.text_nl
    assert found.action == "export"
    assert s._ng_decision_explanation_value(c) == found.text_en
    c.hass.config.language = "nl"
    assert s._ng_decision_explanation_value(c) == found.text_nl


@pytest.mark.parametrize("state", EXECUTION_STATES)
def test_ac6_only_prepared_and_running_are_active(state) -> None:
    c = _coord(_report(state))
    active = state in (EXECUTION_STATE_PREPARED, EXECUTION_STATE_RUNNING)
    assert (s._active_target(c) is not None) is active
    if not active:
        assert s._planned_power_value(c) == 0.0
        attrs = s._planned_power_attributes(c)
        assert not {"target_intent", "target_power_kw"} & attrs.keys()
        assert attrs.get("display_source") != "execution_target"
        assert s._ng_next_action_value(c) == "self_consume"
        assert s._decision_explanation(c) is c.decision_explanation


@pytest.mark.parametrize("report", [None, {}, _report("idle")])
def test_ac7_no_target_is_the_default_display(report) -> None:
    c = _coord(report)
    assert s._planned_power_value(c) == 0.0
    attrs = s._planned_power_attributes(c)
    attrs.pop("display_source", None)  # admitted differs: set without a target
    assert set(attrs) == {
        "planned_power_kw",
        "admitted_power_kw",
        "step_start",
        "sign_convention",
        "estimated_self_consume_kw",
        "estimated_self_consume_basis",
        "decision",
    }
    assert s._ng_next_action_value(c) == "self_consume"
    assert s._decision_explanation(c) is c.decision_explanation


def test_ac7_other_intent_is_not_a_target() -> None:
    report = _report(EXECUTION_STATE_RUNNING, "serve_load")
    assert s._active_target(_coord(report)) is None


def test_ac8_memory_follows_target_and_does_not_leak() -> None:
    c = _coord(_report(EXECUTION_STATE_RUNNING))
    assert s._ng_next_action_value(c) == "export"
    assert c._next_action_last_intent == "export"
    # Mid-quarter the LP row still says self_consume: the display stays export.
    assert s._ng_next_action_value(c) == "export"
    # Recovery without a fresh read-back shows the remembered target action.
    import custom_components.alpha_ems_manager.sensor as mod

    mod_marker = mod._recovery_marker
    try:
        mod._recovery_marker = lambda _c: "recovering"
        assert s._ng_next_action_value(c) == "export"
    finally:
        mod._recovery_marker = mod_marker
    # The execution goes idle: the next quarter shows the LP row again.
    c.data = {"control": {"execution": _report("idle")}}
    assert s._ng_next_action_value(c) == "self_consume"
    assert c._next_action_last_intent == "self_consume"


def _at(monkeypatch, moment) -> None:
    monkeypatch.setattr(s.dt_util, "utcnow", lambda: moment)


def _row_power(report, kw) -> None:
    report["admitted_plan"]["rows"][0]["battery_kwh"] = abs(kw) / 4.0


@pytest.mark.parametrize(
    ("intent", "kw", "action", "word"),
    [
        ("grid_charge", 9.5, "charge", "charging"),
        ("net_export", -3.9, "export", "exporting"),
    ],
)
def test_running_target_beats_an_lp_hold_row(monkeypatch, intent, kw, action, word):
    _at(monkeypatch, datetime(2026, 12, 30, 15, 50, tzinfo=UTC))
    report = _report(EXECUTION_STATE_RUNNING, intent, applied=kw)
    _row_power(report, kw)
    c = _coord(report)
    assert s._planned_power_value(c) == kw
    assert s._ng_next_action_value(c) == action
    assert word in s._decision_explanation(c).text_en


@pytest.mark.parametrize(
    ("moment", "shown"),
    [
        (datetime(2026, 12, 30, 15, 59, 59, tzinfo=UTC), True),
        (T1, False),
        (datetime(2026, 12, 30, 16, 5, tzinfo=UTC), False),
    ],
)
def test_target_stays_after_an_early_stop_until_window_end(monkeypatch, moment, shown):
    _at(monkeypatch, datetime(2026, 12, 30, 15, 50, tzinfo=UTC))
    report = _report(EXECUTION_STATE_RUNNING, "grid_charge", applied=-9.5)
    _row_power(report, 9.5)
    c = _coord(report)
    assert s._planned_power_value(c) == 9.5
    # Early stop: the report is idle and the executing quarter is closed.
    c.data = {
        "control": {"execution": {"state": "idle", "stop_reason": "target_reached"}}
    }
    _at(monkeypatch, moment)
    assert s._planned_power_value(c) == (9.5 if shown else 0.0)
    assert (s._ng_next_action_value(c) == "charge") is shown
    assert ("display_source" in s._planned_power_attributes(c)) is shown
