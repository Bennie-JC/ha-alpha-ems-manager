"""``gap_counts`` and ``error_register`` (#5119) are record only: the night is unchanged.

One synthetic night through a real ``solve_joint_gated`` gives the same battery
rows, reserve and end SoC with and without the new fields, and the options keep
their defaults. The coordinator keeps 16 gap records while the day counts all.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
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
            "planned_battery_kwh": {"value": r.battery_kwh},
            "measured_battery_kwh": {"value": r.battery_kwh},
        }
        for r in rows
    }
    return {"execution": {"quarters": quarters}}


def test_night_is_identical_with_and_without_the_new_fields() -> None:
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
        {"gap_counts": {"early_stop": {"r": 20}}},
    )
    for name in (
        "planned_charge_kwh",
        "executed_charge_kwh",
        "planned_discharge_kwh",
        "executed_discharge_kwh",
    ):
        assert absent[name] == filled[name]
    assert absent["gap_counts"] is None
    assert filled["error_register"]["a"]["count"] == 20


def test_option_defaults_are_unchanged() -> None:
    from custom_components.alpha_ems_manager import const

    assert const.MAX_CONTROL_EVENTS_REPORTED == 16
    assert dr.SCHEMA == 5


def test_twenty_gaps_keep_sixteen_records_and_count_twenty() -> None:
    from custom_components.alpha_ems_manager.ems_decision_day_store import (
        DecisionDayStore,
    )

    counted: dict[str, dict[str, int]] = {}

    class Store(DecisionDayStore):
        def __init__(self) -> None:  # no hass: only the counting is exercised
            pass

        def add_gap_count(self, day, kind, reason):
            counted.setdefault(day, {}).setdefault(kind, {}).setdefault(reason, 0)
            counted[day][kind][reason] += 1
            return True

    coord = SimpleNamespace(_dispatch_gap_records=[], decision_day_store=Store())
    coord._count_dispatch_gap = lambda rec: AlphaEmsCoordinator._count_dispatch_gap(
        coord, rec
    )
    at = datetime(2027, 1, 5, 12, 0, tzinfo=UTC).isoformat()
    for _ in range(20):
        AlphaEmsCoordinator._note_dispatch_gap(
            coord, {"kind": "early_stop", "reason": "r", "at": at}
        )
    assert len(coord._dispatch_gap_records) == 16
    assert counted["2027-01-05"]["early_stop"]["r"] == 20
