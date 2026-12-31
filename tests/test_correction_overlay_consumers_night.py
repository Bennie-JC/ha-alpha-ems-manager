"""Night fixture (#5244, Mode: shadow): overlay absent vs present, same battery plan.

The overlay is read by reports and learning evidence only; the executed
battery plan (charge/discharge/hold rows, end SoC, reserve) never reads it.
"""

from __future__ import annotations

from datetime import date

from custom_components.alpha_ems_manager.ems.insight.performance_windows import (
    build_performance_windows,
)
from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan
from tests.ems.optimizer.test_natural_hold import INV, _battery
from tests.test_correction_overlay_consumers import (
    _corr,
    _overlay,
    _rows,
)


def _night() -> Problem:
    n = 32
    return Problem(
        steps=n,
        step_h=0.25,
        import_price=[0.10] * 16 + [0.40] * 16,
        export_price=[0.0] * n,
        load_kwh=[0.3] * n,
        pv_kwh=[0.0] * n,
        battery=_battery(),
        inverter=INV,
        soc0_kwh=2.0,
    )


def _plan_rows(plan):
    return (
        plan.status,
        plan.end_soc_kwh,
        getattr(plan, "charge_kwh", None),
        getattr(plan, "discharge_kwh", None),
        getattr(plan, "soc_kwh", None),
    )


def test_night_plan_same_with_overlay_absent_and_present() -> None:
    before = _plan_rows(solve_plan(_night()))
    today = date(2026, 6, 20)
    build_performance_windows(_rows(), today)
    ov = _overlay(_corr("2026-06-19", 9.0))
    build_performance_windows(_rows(), today, overlay=ov)
    assert _plan_rows(solve_plan(_night())) == before
