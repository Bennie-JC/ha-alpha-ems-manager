"""Diagnostics-only ``expected_boiler`` classification: the night is unchanged.

The ``expected_boiler`` empty-sensor class lives in the diagnostics block only.
On one synthetic night a real ``solve_joint_gated`` gives the same plan rows and
reserve before and after the classification is called.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from custom_components.alpha_ems_manager.ems.execution.translate import (
    plan_to_quarter_rows,
)
from custom_components.alpha_ems_manager.ems_bridge import solve_joint_gated
from custom_components.alpha_ems_manager.sensor_provider import classify_empty

from .ems.lp_scenario_helpers import STEPS_PER_DAY as N
from .ems.lp_scenario_helpers import battery, make_problem


def _night_problem():
    price = []
    for q in range(N):
        hour = (18 + q // 4) % 24
        price.append(0.40 if hour in (18, 19, 20) else 0.06 if 1 <= hour < 5 else 0.18)
    export = [max(0.0, x - 0.03) for x in price]
    return make_problem(
        price, export, [0.15] * N, [0.0] * N, battery(capacity_kwh=8.0, wear=0.0), 6.0
    )


def _fingerprint(problem):
    plan = solve_joint_gated(problem, time_limit_s=10.0)
    rows = plan_to_quarter_rows(plan, datetime(2027, 1, 5, 18, 0, tzinfo=UTC))
    return {
        "rows": [
            (r.start.isoformat(), r.action, round(r.battery_kwh, 6)) for r in rows
        ],
        "reserve_min_soc_frac": problem.battery.min_soc_frac,
        "end_soc_kwh": round(plan.end_soc_kwh, 6),
    }


def test_night_rows_and_reserve_unchanged_by_boiler_classification() -> None:
    before = _fingerprint(_night_problem())
    coord = SimpleNamespace(
        ems_shadow=SimpleNamespace(ev_view=SimpleNamespace(reason="x")),
        entry=SimpleNamespace(entry_id="e1", title="t", data={}, options={}),
        config=SimpleNamespace(),
    )
    assert classify_empty(coord, "expected_boiler", "not_planned") == "expected_empty"
    assert classify_empty(coord, "expected_boiler", "invalid_options") == "fault"
    after = _fingerprint(_night_problem())
    assert before["rows"]
    assert after == before
