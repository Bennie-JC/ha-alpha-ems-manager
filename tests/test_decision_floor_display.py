"""The decision display names the rounded write floor, never the policy floor.

Both real call sites of the decision view are driven (the destination sensor
attributes and the planned-power attributes) with real ``BatteryReserve``
objects in the three emergency-reserve states.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.battery import BatteryReserve
from custom_components.alpha_ems_manager.ems.execution.decision import (
    REASON_BELOW_RESERVE,
    QuarterDecision,
    as_view,
)

T0 = datetime(2026, 12, 26, 10, 0, tzinfo=UTC)
POLICY_FLOOR = 40.0

#: Emergency reserve off, on but not raised, and on and raised. The policy
#: floor (40) differs from every rounded write floor (13, 13, 34).
RESERVES = {
    "off": (BatteryReserve(12.0, POLICY_FLOOR, "configured", None), 13),
    "on_not_raised": (BatteryReserve(12.0, POLICY_FLOOR, "configured", 12.0), 13),
    "on_raised": (BatteryReserve(12.0, POLICY_FLOOR, "configured", 33.0), 34),
}
#: The reported case: policy 40, rounded write floor 41.
REPORTED = BatteryReserve(40.0, POLICY_FLOOR, "configured", 40.0)


def _decision() -> QuarterDecision:
    return QuarterDecision(
        start=T0,
        action="hold",
        power_kw=0.0,
        reason=REASON_BELOW_RESERVE,
        purchase_class=None,
        floor_kwh=9.348,
        plan_id="p1",
    )


def _coordinator(reserve: BatteryReserve | None) -> SimpleNamespace:
    plan = SimpleNamespace(
        state=SimpleNamespace(limits=object()),
        reserve=reserve,
    )
    decision = _decision()
    return SimpleNamespace(
        current_quarter_decision=lambda: decision,
        backup_reserve=SimpleNamespace(fresh_readback_pct=lambda: None),
        read_soc_percent=lambda: 40.4,
        decision_explanation=None,
        battery_plan=plan,
    )


@pytest.fixture(autouse=True)
def _stubs(monkeypatch):
    monkeypatch.setattr(sensor_module, "_plan_meta", lambda _c: {})
    monkeypatch.setattr(sensor_module, "_display_only_meta", lambda _c: {})
    monkeypatch.setattr(sensor_module, "_self_consume_power_kw", lambda _c: None)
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
            display_alternative=None,
            display_alternative_cost_eur=None,
            best_alternative=None,
            best_alternative_benefit_eur=None,
            best_alternative_cost_eur=None,
            best_alternative_reason=None,
            display_benefit_eur=None,
            display_chosen_cost_eur=None,
            display_reasons=None,
            text_full_en="",
            text_full_nl="",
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


def _planned(coord) -> dict:
    return sensor_module._planned_power_attributes(coord)["decision"]


def _explanation(coord) -> dict:
    return sensor_module._ng_decision_explanation_attributes(coord)["decision"]


SITES = pytest.mark.parametrize("site", [_planned, _explanation])


def test_reported_case_names_the_rounded_floor_41() -> None:
    assert REPORTED.rounded_write_floor_percent == 41
    for site in (_planned, _explanation):
        view = site(_coordinator(REPORTED))
        assert view["floor_pct"] == 41
        assert view["floor_basis"] == "rounded_write_floor"
        assert view["reason"] == REASON_BELOW_RESERVE


@SITES
@pytest.mark.parametrize("state", list(RESERVES))
def test_floor_pct_follows_rounded_write_floor_not_policy(site, state) -> None:
    reserve, expected = RESERVES[state]
    assert reserve.effective_min_soc_percent == POLICY_FLOOR
    assert reserve.rounded_write_floor_percent == expected
    view = site(_coordinator(reserve))
    assert view["floor_pct"] == expected
    assert view["floor_pct"] != POLICY_FLOOR
    assert view["floor_basis"] == "rounded_write_floor"


@SITES
def test_reason_action_power_and_floor_kwh_are_unchanged(site) -> None:
    decision = _decision()
    view = site(_coordinator(REPORTED))
    base = as_view(decision, None)
    assert {k: v for k, v in view.items() if k in base} == base
    assert view["reason"] == REASON_BELOW_RESERVE
    assert decision.floor_kwh == 9.348


@SITES
def test_no_reserve_adds_no_floor_attributes(site) -> None:
    view = site(_coordinator(None))
    assert "floor_pct" not in view
    assert "floor_basis" not in view
