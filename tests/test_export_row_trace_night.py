"""``export_row_trace`` is shadow only: the night plan is equal with and without it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np

from custom_components.alpha_ems_manager.ems.execution.translate import RowSpec
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems_runner import (
    export_row_trace,
    lp_export_target,
)

from .test_investment_plan_unchanged import _night_problem

T0 = datetime(2027, 1, 5, 22, 0, tzinfo=UTC)


def _rows(result) -> list[RowSpec]:
    rows = []
    for i, (c, d) in enumerate(
        zip(result.charge_ac_kwh, result.discharge_ac_kwh, strict=True)
    ):
        start = T0 + timedelta(minutes=15 * i)
        action = "charge" if c > 0 else "export" if d > 0 else "hold"
        rows.append(
            RowSpec(
                start,
                start + timedelta(minutes=15),
                action,
                float(max(c, d)),
                float(c),
                float(d),
                0.0,
                0.0,
            )
        )
    return rows


def _plan_arrays(result):
    return (
        result.charge_ac_kwh.copy(),
        result.discharge_ac_kwh.copy(),
        result.soc_kwh.copy(),
        result.emergency_floor_kwh,
        result.physical_floor_kwh,
    )


def test_night_plan_rows_and_reserve_equal_with_trace_present_and_absent() -> None:
    absent = build_and_solve(_night_problem(0.0))
    present = build_and_solve(_night_problem(0.0))
    rows = _rows(present)
    for row in rows:  # charge, discharge and hold rows are all traced
        record = export_row_trace(rows, row.start, commanded_battery_kw=1.0)
        assert record["row_class"] in {"none", "not_executable", "leading_run"}
    export_row_trace(rows, T0 + timedelta(days=3))
    assert float(present.charge_ac_kwh.sum()) > 0.0
    assert float(present.discharge_ac_kwh.sum()) > 0.0
    assert {r.action for r in rows} >= {"charge", "export"}
    for a, b in zip(_plan_arrays(absent), _plan_arrays(present), strict=True):
        assert np.array_equal(a, b)
    assert rows == _rows(present)


def test_night_published_export_target_equal_with_trace_running_and_not() -> None:
    result = build_and_solve(_night_problem(0.0))
    rows = _rows(result)
    now = T0 + timedelta(minutes=30)
    without = lp_export_target(rows, now, 1.0)
    export_row_trace(rows, now, frozenset({rows[0].start}), 0.5)
    with_trace = lp_export_target(rows, now, 1.0)
    assert without == with_trace
