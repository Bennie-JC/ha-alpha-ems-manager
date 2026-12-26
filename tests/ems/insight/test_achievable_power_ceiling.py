"""quarter_ceiling_kw: the read-only planner ceiling (#4149)."""

from __future__ import annotations

from custom_components.alpha_ems_manager.ems.insight.achievable_power import (
    CHARGE_POWER_MARGIN_FRACTION,
    AchievablePowerState,
)


def test_quarter_ceiling_without_learning_is_configured_with_margin() -> None:
    state = AchievablePowerState()
    charge = state.quarter_ceiling_kw("charge", 50.0, 8.0)
    assert charge == 8.0 * (1.0 - CHARGE_POWER_MARGIN_FRACTION)
    assert state.quarter_ceiling_kw("discharge", 50.0, 6.0) == 6.0
    assert state.quarter_ceiling_kw("charge", None, 8.0) == charge
    assert state.quarter_ceiling_kw("charge", 50.0, None) is None
    assert state.guards == {} and state.dirty is False
