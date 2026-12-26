"""The decision display names the rounded write floor, never the policy floor."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.ems.execution.decision import (
    REASON_BELOW_RESERVE,
    QuarterDecision,
    as_view,
)
from custom_components.alpha_ems_manager.sensor import _decision_display


def _decision() -> QuarterDecision:
    return QuarterDecision(
        start=datetime(2026, 12, 26, 10, 0, tzinfo=UTC),
        action="hold",
        power_kw=0.0,
        reason=REASON_BELOW_RESERVE,
        purchase_class=None,
        floor_kwh=9.348,
        plan_id="p1",
    )


def _coordinator(policy: float, rounded: float | None) -> SimpleNamespace:
    reserve = (
        None
        if rounded is None
        else SimpleNamespace(
            effective_min_soc_percent=policy, rounded_write_floor_percent=rounded
        )
    )
    plan = SimpleNamespace(state=SimpleNamespace(limits=object()), reserve=reserve)
    return SimpleNamespace(battery_plan=plan)


@pytest.mark.parametrize(
    ("emergency", "policy", "rounded"),
    [("off", 40.0, 41.0), ("on_not_raised", 40.0, 41.0), ("on_raised", 15.0, 31.0)],
)
def test_floor_pct_follows_rounded_write_floor_not_policy(
    emergency: str, policy: float, rounded: float
) -> None:
    decision = _decision()
    view = _decision_display(_coordinator(policy, rounded), decision)
    assert view["floor_pct"] == rounded
    assert view["floor_pct"] != policy
    assert view["floor_basis"] == "rounded_write_floor"
    # Reason, action, power stay as the plain view reports them.
    base = as_view(decision, None)
    assert {k: v for k, v in view.items() if k in base} == base
    assert view["reason"] == REASON_BELOW_RESERVE
    assert decision.floor_kwh == 9.348


def test_no_plan_floor_adds_no_floor_attributes() -> None:
    view = _decision_display(_coordinator(40.0, None), _decision())
    assert "floor_pct" not in view
    assert "floor_basis" not in view
