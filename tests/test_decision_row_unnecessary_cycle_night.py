"""``unnecessary_cycle_*`` (#5124) are record only: the night stays unchanged.

One synthetic night through a real ``solve_joint_gated`` gives the same battery
rows, reserve and end SoC with and without cycle data in the decision row; the
new fields never feed back into planning. All cycles and prices are synthetic.
"""

from __future__ import annotations

from datetime import UTC, datetime

from custom_components.alpha_ems_manager.ems.execution.translate import (
    plan_to_quarter_rows,
)
from custom_components.alpha_ems_manager.ems.insight import decision_row as dr
from custom_components.alpha_ems_manager.ems_bridge import solve_joint_gated

from .ems.lp_scenario_helpers import STEPS_PER_DAY as N
from .ems.lp_scenario_helpers import battery, make_problem


def _night():
    price = [
        0.40
        if (18 + q // 4) % 24 in (18, 19, 20)
        else 0.06
        if 1 <= (18 + q // 4) % 24 < 5
        else 0.18
        for q in range(N)
    ]
    export = [max(0.0, x - 0.03) for x in price]
    problem = make_problem(
        price, export, [0.15] * N, [0.0] * N, battery(capacity_kwh=8.0, wear=0.0), 6.0
    )
    plan = solve_joint_gated(problem, time_limit_s=10.0)
    rows = plan_to_quarter_rows(plan, datetime(2027, 1, 5, 18, 0, tzinfo=UTC))
    return problem, plan, rows


def _sections(rows):
    quarters = {
        r.start.strftime("%H:%M"): {
            "quarter_start": r.start.isoformat(),
            "price": 0.10,
            "planned_battery_kwh": {"value": r.battery_kwh},
            "measured_battery_kwh": {"value": r.battery_kwh},
        }
        for r in rows
    }
    return {
        "execution": {"quarters": quarters},
        "quarter_history": {"quarters": quarters},
    }


def test_night_is_identical_with_and_without_cycle_data() -> None:
    problem_a, plan_a, rows_a = _night()
    problem_b, plan_b, rows_b = _night()
    sig = lambda rows: [(r.start, r.action, round(r.battery_kwh, 6)) for r in rows]  # noqa: E731
    assert sig(rows_a) == sig(rows_b)
    assert problem_a.battery.min_soc_frac == problem_b.battery.min_soc_frac
    assert round(plan_a.end_soc_kwh, 6) == round(plan_b.end_soc_kwh, 6)

    cycle = {
        "start": "2027-01-05T18:00:00+00:00",
        "end": "2027-01-05T21:00:00+00:00",
        "charged_kwh": 2.0,
        "discharged_kwh": 2.0,
    }
    absent = dr.build_decision_row("2027-01-05", _sections(rows_a), {}, {})
    filled = dr.build_decision_row(
        "2027-01-05",
        _sections(rows_b),
        {},
        {"cycle_details": [cycle], "cycle_wear_eur_per_dc_kwh": 0.02},
    )
    for name in (
        "planned_charge_kwh",
        "executed_charge_kwh",
        "planned_discharge_kwh",
        "executed_discharge_kwh",
    ):
        assert absent[name] == filled[name]
    assert absent["unnecessary_cycle_kwh"] is None
    assert filled["unnecessary_cycle_count"] == 1  # flat 0.10: flagged
    assert filled["error_register"]["d"]["source"] == "cycle_settlements"
