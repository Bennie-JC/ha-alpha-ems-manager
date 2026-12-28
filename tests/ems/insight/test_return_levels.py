"""Tests for the theoretical/achievable/realised return levels (pure)."""

from __future__ import annotations

from datetime import date

from custom_components.alpha_ems_manager.ems.insight.day_history import FinanceDay
from custom_components.alpha_ems_manager.ems.insight.return_levels import (
    return_levels,
)
from custom_components.alpha_ems_manager.sensor_provider import (
    SAVINGS_LEVEL_INCL_STORED_VALUE,
)

SCOPE_NAMES = ("day", "last_7_days", "month")


def _day(d: str, *, hind=1.0, plan=2.0, real=3.0, base=5.0) -> FinanceDay:
    return FinanceDay(
        date=d,
        hindsight_cost_eur=hind,
        planned_net_cost_eur=plan,
        actual_net_cost_eur=real,
        plain_self_consumption_cost_eur=base,
    )


def test_single_day_levels_and_gap() -> None:
    out = return_levels([_day("2026-12-10")])
    day = out["day"]
    assert day["theoretical_saving_eur"] == 4.0
    assert day["achievable_saving_eur"] == 3.0
    assert day["realised_saving_eur"] == 2.0
    assert day["plan_gap_eur"] == 1.0
    assert (day["days"], day["complete_days"], day["reason"]) == (1, 1, None)
    assert set(out) == {"day", "last_7_days", "last_7_days_by_regime", "month"}


def test_window_is_calendar_dates_with_gap_and_old_row_excluded() -> None:
    rows = [
        _day("2026-12-03"),  # older than the window (10 - 6 = 04)
        _day("2026-12-04"),
        _day("2026-12-07"),  # 05, 06, 08, 09 have no row
        _day("2026-12-10"),
    ]
    w = return_levels(rows)["last_7_days"]
    assert w["days"] == 3
    assert w["realised_cost_eur"] == 9.0
    assert return_levels(rows)["month"]["days"] == 4
    assert w["window"] == "2026-12-04/2026-12-10"
    assert return_levels(rows)["day"]["window"] == "2026-12-10/2026-12-10"
    assert return_levels([])["day"]["window"] is None


def test_missing_hindsight_is_none_not_zero() -> None:
    out = return_levels([_day("2026-12-10", hind=None)])["day"]
    assert out["theoretical_cost_eur"] is None
    assert out["theoretical_saving_eur"] is None
    assert "theoretical cost missing" in out["reason"]
    assert out["complete_days"] == 0
    assert out["realised_saving_eur"] == 2.0


def test_missing_baseline_gives_no_saving() -> None:
    out = return_levels([_day("2026-12-10", base=None)])["day"]
    assert out["realised_cost_eur"] == 3.0
    assert out["realised_saving_eur"] is None
    assert out["plan_gap_eur"] is None
    assert out["reason"]


def test_partial_days_only_sum_where_baseline_present() -> None:
    rows = [_day("2026-12-09", base=None), _day("2026-12-10")]
    m = return_levels(rows)["month"]
    assert m["realised_cost_eur"] == 6.0
    assert m["realised_saving_eur"] == 2.0
    assert m["complete_days"] == 1


def test_empty_input() -> None:
    out = return_levels([])
    for scope in (out[s] for s in ("day", "last_7_days", "month")):
        assert scope["realised_cost_eur"] is None
        assert scope["days"] == 0
        assert scope["reason"]


def test_month_boundary_and_reference() -> None:
    rows = [_day("2026-11-30"), _day("2026-12-01")]
    out = return_levels(rows)
    assert out["month"]["days"] == 1
    assert out["last_7_days"]["days"] == 2
    assert return_levels(rows, date(2026, 11, 30))["day"]["days"] == 1


def test_stored_figures_are_used_as_is_and_rows_untouched() -> None:
    """AC-5: nothing is recomputed (an odd stored plan cost passes through)."""
    row = _day("2026-12-10", plan=-7.5)
    before = dict(vars(row))
    out = return_levels([row])["day"]
    assert out["achievable_cost_eur"] == -7.5
    assert out["achievable_saving_eur"] == 12.5
    assert vars(row) == before


def test_reason_names_the_specific_achievable_reason() -> None:
    day = _day("2026-12-10", plan=None)
    day.reasons = {"planned_net_cost_eur": "regret_not_stored"}
    out = return_levels([day])["day"]
    assert out["achievable_cost_eur"] is None
    assert out["achievable_saving_eur"] is None
    assert out["complete_days"] == 0
    assert "achievable cost missing (regret_not_stored)" in out["reason"]


def test_present_achievable_counts_the_day_complete() -> None:
    assert return_levels([_day("2026-12-10", plan=0.0)])["day"]["complete_days"] == 1


def test_scopes_name_baseline_level_wear_and_stored_value() -> None:
    levels = return_levels([_day("2027-01-05")])
    empty = return_levels([])
    for block in (*(levels[s] for s in SCOPE_NAMES), *(empty[s] for s in SCOPE_NAMES)):
        assert block["baseline"] == "plain_self_consumption"
        assert block["level"] == "realised_incl_stored_value"
        assert block["level"] == SAVINGS_LEVEL_INCL_STORED_VALUE
        assert block["wear_included"] is True
        assert block["stored_value_included"] is True


def _paired(d: str, cash, *, base=5.0, real=3.0) -> FinanceDay:
    return FinanceDay(
        date=d,
        actual_net_cost_eur=real,
        plain_self_consumption_cost_eur=base,
        cash_saving_eur=cash,
    )


def test_two_savings_are_separate_keys_over_the_same_days() -> None:
    rows = [
        _paired("2026-12-08", 1.5),
        _paired("2026-12-09", None),  # no cash saving: excluded from both
        _paired("2026-12-10", 0.5, base=None),  # no baseline: excluded from both
        _paired("2026-12-11", 0.25, real=1.0),
    ]
    month = return_levels(rows)["month"]
    assert month["saving_vs_no_battery_eur"] == 1.75
    assert month["saving_vs_plain_self_consumption_eur"] == 6.0  # (5-3) + (5-1)
    assert month["saving_days_used"] == ["2026-12-08", "2026-12-11"]
    assert month["saving_days_excluded"] == [
        {"date": "2026-12-09", "reasons": ["cash_saving_eur missing"]},
        {"date": "2026-12-10", "reasons": ["plain_self_consumption_cost_eur missing"]},
    ]
    assert month["days"] == 4
    # Existing realised saving keeps its own day set (AC-5: unchanged).
    assert month["realised_saving_eur"] == 8.0


def test_saving_keys_are_none_not_zero_without_a_usable_day() -> None:
    for block in (
        *(return_levels([_paired("2026-12-10", None)])[s] for s in SCOPE_NAMES),
        *(return_levels([])[s] for s in SCOPE_NAMES),
    ):
        assert block["saving_vs_no_battery_eur"] is None
        assert block["saving_vs_plain_self_consumption_eur"] is None
        assert block["saving_days_used"] == []


def test_no_battery_saving_is_never_derived_from_a_cash_level_and_a_return() -> None:
    """A cash level (cost_without_battery_eur) must not enter either saving."""
    base = _paired("2026-12-10", 1.5)
    with_level = FinanceDay(**{**base.__dict__, "cost_without_battery_eur": 99.0})
    a = return_levels([base])["day"]
    b = return_levels([with_level])["day"]
    assert a["saving_vs_no_battery_eur"] == b["saving_vs_no_battery_eur"] == 1.5
    assert (
        a["saving_vs_plain_self_consumption_eur"]
        == b["saving_vs_plain_self_consumption_eur"]
        == 2.0
    )


def _regime(d: date) -> str:
    return "post_netting_2027" if d >= date(2027, 1, 1) else "netting"


def _window_rows() -> list[FinanceDay]:
    return [_day(f"2026-12-{n}") for n in (28, 29, 30, 31)] + [
        _day(f"2027-01-0{n}") for n in (1, 2, 3)
    ]


def test_last_7_days_covers_only_the_newest_regime() -> None:
    out = return_levels(_window_rows(), regime_of=_regime)
    week = out["last_7_days"]
    assert week["regime"] == "post_netting_2027"
    assert week["days"] == 3
    assert week["window"] == "2027-01-01/2027-01-03"
    assert week["excluded_other_regime_days"] == 4
    assert week["realised_cost_eur"] == 9.0


def test_by_regime_scopes_add_up_to_the_window() -> None:
    out = return_levels(_window_rows(), regime_of=_regime)
    by = out["last_7_days_by_regime"]
    assert set(by) == {"netting", "post_netting_2027"}
    assert by["netting"]["days"] == 4
    assert by["post_netting_2027"]["days"] == 3
    assert sum(v["days"] for v in by.values()) == 7


def test_window_inside_one_regime_is_unchanged_and_gap_stays_absent() -> None:
    rows = [_day("2026-12-10"), _day("2026-12-12"), _day("2026-12-14")]
    out = return_levels(rows, regime_of=_regime)
    week = out["last_7_days"]
    assert week["days"] == 3
    assert week["excluded_other_regime_days"] == 0
    assert week["realised_cost_eur"] == 9.0
    assert out["last_7_days_by_regime"]["netting"]["days"] == 3


def test_stored_regime_wins_over_the_date() -> None:
    rows = _window_rows()
    rows[-1] = FinanceDay(**{**rows[-1].__dict__, "regime": "netting"})
    out = return_levels(rows, regime_of=_regime)
    assert out["last_7_days"]["regime"] == "netting"
    assert out["last_7_days"]["days"] == 5


def test_default_regime_of_and_empty_input() -> None:
    assert return_levels(_window_rows())["last_7_days"]["days"] == 3
    out = return_levels([])
    assert out["last_7_days"]["regime"] is None
    assert out["last_7_days_by_regime"] == {}


def test_battery_plan_is_unchanged_by_the_regime_split() -> None:
    """Financial layer only: same battery rows and reserve before and after."""
    from custom_components.alpha_ems_manager import ems_bridge
    from custom_components.alpha_ems_manager.ems_runner import solve_joint
    from tests.test_ems_bridge import _snap

    def solve() -> object:
        problem = ems_bridge.build_problem_inputs(_snap()).inputs.problem
        plan = solve_joint(problem, time_limit_s=10.0)
        return [
            (s.charge_ac_kwh, s.discharge_ac_kwh, getattr(s, "soc_kwh", None))
            for s in plan.steps
        ], plan.intents

    before = solve()
    return_levels(_window_rows(), regime_of=_regime)
    assert solve() == before
