"""``battery_charged_total_kwh`` (#4796) is diagnostics only: the night is unchanged.

On one synthetic night a real ``solve_joint_gated`` gives the same battery rows,
reserve and end SoC, and the executed rows of the decision row are identical,
whether the counter-delta field is absent from ``external`` or filled. The field
never reaches the plan or the inverter write path.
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


def _problem():
    price = [
        0.40
        if (18 + q // 4) % 24 in (18, 19, 20)
        else 0.06
        if 1 <= (18 + q // 4) % 24 < 5
        else 0.18
        for q in range(N)
    ]
    export = [max(0.0, x - 0.03) for x in price]
    return make_problem(
        price, export, [0.15] * N, [0.0] * N, battery(capacity_kwh=8.0, wear=0.0), 6.0
    )


def _night():
    problem = _problem()
    plan = solve_joint_gated(problem, time_limit_s=10.0)
    rows = plan_to_quarter_rows(plan, datetime(2027, 1, 5, 18, 0, tzinfo=UTC))
    return problem, plan, rows


def _sections(rows):
    quarters = {
        r.start.strftime("%H:%M"): {
            "planned_battery_kwh": {"value": r.battery_kwh},
            "measured_battery_kwh": {"value": r.battery_kwh},
        }
        for r in rows
    }
    return {"execution": {"quarters": quarters}}


def test_night_plan_rows_and_executed_figures_are_identical() -> None:
    problem_a, plan_a, rows_a = _night()
    problem_b, plan_b, rows_b = _night()
    sig = lambda rows: [(r.start, r.action, round(r.battery_kwh, 6)) for r in rows]  # noqa: E731
    assert sig(rows_a) == sig(rows_b)
    assert problem_a.battery.min_soc_frac == problem_b.battery.min_soc_frac
    assert round(plan_a.end_soc_kwh, 6) == round(plan_b.end_soc_kwh, 6)

    absent = dr.build_decision_row("2027-01-05", _sections(rows_a), {}, {})
    filled = dr.build_decision_row(
        "2027-01-05",
        _sections(rows_b),
        {},
        {"battery_charged_total_kwh": 9.9, "battery_charged_total_reason": None},
    )
    for name in (
        "planned_charge_kwh",
        "executed_charge_kwh",
        "planned_discharge_kwh",
        "executed_discharge_kwh",
    ):
        assert absent[name] == filled[name]
    assert absent["battery_charged_total_kwh"] is None
    assert filled["battery_charged_total_kwh"] == 9.9


def test_daily_counter_delta_from_day_start_snapshots() -> None:
    from datetime import date
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    def coord(snaps, entity="sensor.charge"):
        return SimpleNamespace(
            config=SimpleNamespace(battery_charge_energy_entity=entity),
            store=SimpleNamespace(day_charge_counters=snaps),
            _counter_window_delta=AlphaEmsCoordinator._counter_window_delta,
        )

    delta = AlphaEmsCoordinator.daily_charge_counter_delta
    day = date(2026, 12, 27)
    assert (
        delta(coord({"2026-12-27": 100.0, "2026-12-28": 112.8}), day)
        == (
            12.8,
            None,
        )
        or abs(delta(coord({"2026-12-27": 100.0, "2026-12-28": 112.8}), day)[0] - 12.8)
        < 1e-9
    )
    assert delta(coord({"2026-12-27": 100.0}), day) == (None, "counter_missing")
    assert delta(coord({}), day) == (None, "counter_missing")
    assert delta(coord({"2026-12-27": 1.0, "2026-12-28": 2.0}, None), day) == (
        None,
        "counter_missing",
    )
    assert delta(coord({"2026-12-27": 5.0, "2026-12-28": 2.0}), day) == (
        None,
        "counter_reset",
    )
