"""The backup-reserve read-back key never feeds the battery plan (night fixture)."""

from __future__ import annotations

import numpy as np

from custom_components.alpha_ems_manager.ems.emergency_reserve.runtime import (
    emergency_reserve_diagnostics,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
    ReserveDecision,
    RiskAssessment,
    RiskLevel,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from tests.forecast_helpers import NORMAL, local
from tests.test_investment_plan_unchanged import _night_problem


def _decision() -> ReserveDecision:
    return ReserveDecision(
        enabled=True,
        risk=RiskAssessment(
            level=RiskLevel.NORMAL,
            reason_code="none",
            reason="",
            window_start=None,
            window_end=None,
            expected_duration=None,
            since=local(NORMAL, 12, 0),
        ),
        floor_frac_per_step=(0.3,),
        current_reserve_frac=0.3,
        current_reserve_kwh=3.0,
        backup_hours=1.0,
        next_change_at=None,
        next_change_frac=None,
        cost_eur=None,
        sources=(),
    )


def test_battery_plan_equal_with_and_without_backup_reserve_readback() -> None:
    before = build_and_solve(_night_problem(0.05))
    plain = emergency_reserve_diagnostics(_decision(), inverter_cutoff_percent=94.0)
    with_key = emergency_reserve_diagnostics(
        _decision(),
        inverter_cutoff_percent=94.0,
        backup_reserve_readback_percent=94.0,
    )
    assert plain["backup_reserve_readback_percent"] is None
    assert with_key["inverter_cutoff_percent"] == 94.0
    assert with_key["backup_reserve_readback_percent"] == 94.0
    after = build_and_solve(_night_problem(0.05))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
