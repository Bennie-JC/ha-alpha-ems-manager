"""next_planned_action follows the LP plan while the LP is the active source."""

from __future__ import annotations

import dataclasses
import re
from datetime import UTC, date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.const import (
    ECONOMIC_ACTION_CHARGE,
    ECONOMIC_ACTION_DISCHARGE,
    ECONOMIC_ACTION_EXPORT,
    ECONOMIC_ACTION_IDLE,
    ECONOMIC_ACTION_OPTIONS,
    ECONOMIC_EUR_PRECISION,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.economic_snapshot import EconomicInterval
from custom_components.alpha_ems_manager.ems.execution.decision import (
    QuarterDecision,
)
from custom_components.alpha_ems_manager.ems_plan_view import (
    LpPlanView,
    build_plan_view,
    quarter_floor,
)

ANCHOR = datetime(2030, 1, 10, 0, 0, tzinfo=UTC)
STEPS = 16
IMPORT = tuple(0.30 - 0.01 * i for i in range(STEPS))
EXPORT = tuple(0.05 + 0.001 * i for i in range(STEPS))


@pytest.fixture(autouse=True)
def _provider_from_forecast(monkeypatch):
    """Serve the household load provider from the fake's measured-so-far value."""
    from custom_components.alpha_ems_manager.sensor_provider import HouseholdLoad

    def load(coordinator):
        forecast = getattr(coordinator, "today_forecast", None)
        value = getattr(forecast, "actual_so_far_kwh", None)
        return HouseholdLoad(total_kwh=value, base_kwh=value, ev_kwh=0.0)

    monkeypatch.setattr(sensor_module, "household_load_today", load)
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.data_provider.measured.household_load_today",
        load,
    )


def _step(i: int, imp: float = 0.0, exp: float = 0.0, grid: float = 0.0):
    return _sc_step(i, imp=imp, exp=exp, grid_charge=grid)


def make_view(anchor: datetime = ANCHOR) -> LpPlanView:
    """An LP plan that charges in steps 8-9 (02:00-02:30) and exports in 12."""
    steps = tuple(
        _step(
            i,
            imp=1.5 if i in (8, 9) else 0.0,
            exp=2.0 if i == 12 else 0.0,
            grid=1.5 if i in (8, 9) else 0.0,
        )
        for i in range(STEPS)
    )
    return LpPlanView(
        anchor=anchor,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps, simultaneous_steps=()),
        import_price=IMPORT,
        export_price=EXPORT,
        load_kwh=(0.2,) * STEPS,
        pv_kwh=(0.0,) * STEPS,
        soc0_kwh=3.0,
    )


def lp_charge_target(start: datetime, end: datetime, kwh: float = 3.0) -> dict:
    return {
        "intent": "grid_charge",
        "plan_source": "lp",
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "battery_target_kwh": kwh,
    }


def decisions_from_view(view):
    """One frozen decision per LP step, as the runner attaches them."""
    if view is None:
        return ()
    out = []
    for i, step in enumerate(view.plan.steps):
        net = float(getattr(step, "charge_ac_kwh", 0.0)) - float(
            getattr(step, "discharge_ac_kwh", 0.0)
        )
        action = "charge" if net > 0 else "discharge" if net < 0 else "hold"
        out.append(
            QuarterDecision(
                view.anchor + timedelta(hours=view.step_h * i),
                action,
                abs(net) / view.step_h,
                None,
                None,
                0.0,
                None,
            )
        )
    return tuple(out)


def fake_coordinator(
    *, source: str, view: LpPlanView | None, targets=(), reason="lp_ok"
):
    """A coordinator fake with the real names; the DP outcome is unavailable."""
    coord = MagicMock(spec=AlphaEmsCoordinator)
    coord.ems_live = SimpleNamespace(
        source=source,
        reason=reason,
        blocked_reason=None,
        quarter_decisions=decisions_from_view(view),
    )
    coord.ems_shadow = SimpleNamespace(last_plan_view=view)
    coord.current_quarter_decision.side_effect = lambda now=None: (
        AlphaEmsCoordinator.current_quarter_decision(coord, now)
    )
    coord.execution_targets = tuple(targets)
    coord.data = {}
    coord.lp_plan_view.side_effect = lambda: view if source == "lp" else None
    coord.display_plan_view.side_effect = coord.lp_plan_view.side_effect
    coord.plan_projection.return_value = {}
    return coord


def test_lp_charge_wins_over_a_later_dp_campaign():
    view = make_view()
    start = ANCHOR + timedelta(hours=2)
    lp = lp_charge_target(start, start + timedelta(minutes=30))
    # A DP campaign at 04:00 sits in the same list but is not an LP target.
    dp = {
        "intent": "grid_charge",
        "plan_source": "dp",
        "window_start": (ANCHOR + timedelta(hours=4)).isoformat(),
        "window_end": (ANCHOR + timedelta(hours=5)).isoformat(),
        "battery_target_kwh": 9.0,
    }
    coord = fake_coordinator(source="lp", view=view, targets=[dp, lp])

    assert sensor_module._next_planned_action_value(coord) == ECONOMIC_ACTION_CHARGE
    attrs = sensor_module._next_planned_action_attributes(coord)
    assert attrs["starts_at"] == start.isoformat()
    assert attrs["ends_at"] == (start + timedelta(minutes=30)).isoformat()
    assert attrs["planned_kwh"] == 3.0
    assert attrs["price_eur_kwh"] == IMPORT[8]
    # Two steps of 1.5 kWh bought at IMPORT[8] and IMPORT[9].
    bought = IMPORT[8] * 1.5 + IMPORT[9] * 1.5
    assert attrs["expected_value_eur"] == round(-bought, ECONOMIC_EUR_PRECISION)
    assert attrs["reason"] == "lp_ok"
    assert attrs["plan_source"] == "lp"
    assert attrs["basis"] == "lp_plan"


def test_lp_export_uses_the_export_price_and_value():
    view = make_view()
    start = ANCHOR + timedelta(hours=3)
    target = {
        "intent": "net_export",
        "plan_source": "lp",
        "window_start": start.isoformat(),
        "window_end": (start + timedelta(minutes=15)).isoformat(),
        "battery_target_kwh": 2.0,
    }
    coord = fake_coordinator(source="lp", view=view, targets=[target])
    assert sensor_module._next_planned_action_value(coord) == ECONOMIC_ACTION_EXPORT
    attrs = sensor_module._next_planned_action_attributes(coord)
    assert attrs["price_eur_kwh"] == EXPORT[12]
    assert attrs["expected_value_eur"] == round(
        EXPORT[12] * 2.0, ECONOMIC_EUR_PRECISION
    )


def _export_target(index: int, quarters: int = 1) -> dict:
    start = ANCHOR + timedelta(hours=0.25 * index)
    return {
        "intent": "net_export",
        "plan_source": "lp",
        "window_start": start.isoformat(),
        "window_end": (start + timedelta(minutes=15 * quarters)).isoformat(),
        "battery_target_kwh": 2.0,
    }


def _custom_view(steps) -> LpPlanView:
    n = len(steps)
    return LpPlanView(
        anchor=ANCHOR,
        step_h=0.25,
        plan=SimpleNamespace(steps=tuple(steps), simultaneous_steps=()),
        import_price=IMPORT[:n],
        export_price=EXPORT[:n],
        load_kwh=(0.2,) * n,
        pv_kwh=(0.0,) * n,
        soc0_kwh=3.0,
    )


def _attrs(view, target):
    coord = fake_coordinator(source="lp", view=view, targets=[target])
    return sensor_module._next_planned_action_attributes(coord)


def test_net_value_subtracts_the_import_cost_newest_purchase_first():
    attrs = _attrs(make_view(), _export_target(12))
    cost = 1.5 * IMPORT[9] + 0.5 * IMPORT[8]
    assert attrs["net_value_eur"] == round(
        attrs["expected_value_eur"] - cost, ECONOMIC_EUR_PRECISION
    )
    assert attrs["net_value_eur"] < attrs["expected_value_eur"]
    assert "estimate" in attrs["net_value_basis"]


def test_net_value_equals_gross_after_pv_only_charge():
    steps = [_sc_step(i) for i in range(16)]
    steps[9] = _sc_step(9, charge=1.5, grid_charge=0.0)
    steps[12] = _sc_step(12, exp=2.0)
    attrs = _attrs(_custom_view(steps), _export_target(12))
    assert attrs["net_value_eur"] == attrs["expected_value_eur"]


def test_net_value_walk_stops_at_an_earlier_export_step():
    steps = [_sc_step(i) for i in range(16)]
    steps[6] = _sc_step(6, grid_charge=5.0)
    steps[8] = _sc_step(8, exp=1.0)
    steps[10] = _sc_step(10, grid_charge=0.5)
    steps[12] = _sc_step(12, exp=2.0)
    attrs = _attrs(_custom_view(steps), _export_target(12))
    assert attrs["net_value_eur"] == round(
        attrs["expected_value_eur"] - 0.5 * IMPORT[10], ECONOMIC_EUR_PRECISION
    )


def test_net_value_of_charge_is_the_gross_value_and_idle_is_none():
    view = make_view()
    attrs = _attrs(
        view,
        lp_charge_target(
            ANCHOR + timedelta(hours=2), ANCHOR + timedelta(hours=2, minutes=15)
        ),
    )
    assert attrs["net_value_eur"] == attrs["expected_value_eur"]
    coord = fake_coordinator(source="lp", view=view, targets=[], reason="lp_rests")
    idle = sensor_module._next_planned_action_attributes(coord)
    assert idle["net_value_eur"] is None and idle["expected_value_eur"] is None
    stretch = _sc_coord(_sc_view([0.1, 0, 0]))
    attrs = sensor_module._next_planned_action_attributes(stretch)
    assert attrs["expected_value_eur"] == pytest.approx(0.03, abs=1e-6)
    assert attrs["net_value_eur"] == pytest.approx(0.03, abs=1e-6)
    assert attrs["price_eur_kwh"] == pytest.approx(0.3)


def test_net_value_with_real_lp_series_rows():
    from custom_components.alpha_ems_manager.ems_plan_view import lp_series_rows

    # Hand-made case first: the make_view plan.
    hand = _attrs(make_view(), _export_target(12))
    assert hand["net_value_eur"] < hand["expected_value_eur"]
    steps = [_sc_step(i) for i in range(16)]
    steps[8] = _sc_step(8, charge=1.5, imp=1.5, grid_charge=1.5)
    steps[9] = _sc_step(9, charge=1.0, imp=1.0, grid_charge=1.0)
    steps[12] = _sc_step(12, discharge=2.0, exp=2.0)
    view = _custom_view(steps)
    rows = lp_series_rows(view, None)
    assert rows[12]["action"] == "export" and rows[12]["export_kw"] == 8.0
    assert rows[8]["action"] == "charge" and rows[9]["action"] == "charge"
    window_kwh = rows[12]["export_kw"] * 0.25
    bought = {k: rows[k]["import_kw"] * 0.25 for k in (8, 9)}
    cost, left = 0.0, window_kwh
    for k in (9, 8):
        take = min(bought[k], left)
        cost += take * rows[k]["import_price"]
        left -= take
    attrs = _attrs(view, _export_target(12))
    assert attrs["net_value_eur"] == pytest.approx(
        attrs["expected_value_eur"] - cost, abs=1e-3
    )


def test_plan_series_sensor_with_a_smoothed_and_an_overlaid_quarter(monkeypatch):
    """#3058: the series sensor publishes consistent real rows for both."""
    from custom_components.alpha_ems_manager.ems_plan_view import (
        HoldExecutionRecord,
    )

    steps = [
        _sc_step(0, charge=1.0, imp=1.0, grid_charge=1.0),
        _sc_step(1, discharge=1.0, exp=1.0),
        _sc_step(2, charge=1.0, imp=1.0, grid_charge=1.0),
        _sc_step(3, discharge=1.0, exp=1.0),
    ]
    view = _custom_view(steps)
    coord = _sc_coord(view)
    coord.config = SimpleNamespace(
        allow_grid_charging=True, battery_max_discharge_kw=3.0
    )
    coord.hold_execution_record = HoldExecutionRecord(
        quarter_start=(ANCHOR + timedelta(minutes=30)).isoformat(),
        decision="model_self_consume",
        reason="not_live",
    )
    monkeypatch.setattr(
        sensor_module, "_plan_limits_and_executed_floor", lambda c: (None, None)
    )
    rows = sensor_module._lp_series(coord)
    assert [r["action"] for r in rows] == ["charge", "hold", "self_consume", "export"]
    smoothed, overlaid = rows[1], rows[2]
    assert smoothed["battery_kw"] == 0.0
    assert smoothed["import_kw"] == pytest.approx(0.8)  # load 0.2 kWh / 0.25 h
    assert smoothed["export_kw"] == 0.0
    assert overlaid["battery_kw"] == pytest.approx(-0.8)
    assert overlaid["import_kw"] == 0.0 and overlaid["export_kw"] == 0.0
    assert overlaid["soc_pct"] is None
    assert sensor_module._lp_plan_series_value(coord) == 4


def test_targets_before_the_anchor_are_ignored_and_earliest_wins():
    view = make_view()
    old = lp_charge_target(ANCHOR - timedelta(hours=1), ANCHOR)
    late = lp_charge_target(
        ANCHOR + timedelta(hours=3), ANCHOR + timedelta(hours=3, minutes=15)
    )
    soon = lp_charge_target(
        ANCHOR + timedelta(hours=2), ANCHOR + timedelta(hours=2, minutes=15)
    )
    coord = fake_coordinator(source="lp", view=view, targets=[old, late, soon])
    attrs = sensor_module._next_planned_action_attributes(coord)
    assert attrs["starts_at"] == soon["window_start"]


def test_lp_rest_is_idle_and_never_a_dp_campaign():
    coord = fake_coordinator(
        source="lp", view=make_view(), targets=[], reason="lp_rests"
    )
    assert sensor_module._next_planned_action_value(coord) == ECONOMIC_ACTION_IDLE
    attrs = sensor_module._next_planned_action_attributes(coord)
    assert attrs["starts_at"] is None and attrs["ends_at"] is None
    assert attrs["planned_kwh"] is None
    assert attrs["plan_source"] == "lp" and attrs["basis"] == "lp_plan"


def test_lp_state_is_a_valid_option_with_the_dp_outcome_unavailable():
    coord = fake_coordinator(source="lp", view=make_view())
    assert sensor_module._next_planned_action_value(coord) in ECONOMIC_ACTION_OPTIONS


def test_without_an_lp_view_the_meta_names_no_plan_source():
    """The DP constants are gone: no LP view means no plan source, never ``dp``."""
    coord = fake_coordinator(source="dp", view=make_view())
    assert coord.lp_plan_view() is None
    attrs = sensor_module._next_planned_action_attributes(coord)
    assert attrs["plan_source"] is None and attrs["basis"] is None
    assert sensor_module._plan_meta(coord) == {"plan_source": None, "basis": None}


def test_the_dp_plan_source_constants_are_gone():
    from custom_components.alpha_ems_manager import ems_plan_view

    assert not hasattr(ems_plan_view, "PLAN_SOURCE_DP")
    assert not hasattr(ems_plan_view, "PLAN_BASIS_DP")


@pytest.mark.parametrize(
    ("source", "expect_view"), [("lp", True), ("dp", False), ("native", False)]
)
def test_lp_plan_view_follows_the_live_source(source, expect_view):
    view = make_view()
    coord = SimpleNamespace(
        ems_live=SimpleNamespace(source=source),
        ems_shadow=SimpleNamespace(last_plan_view=view),
    )
    got = AlphaEmsCoordinator.lp_plan_view(coord)
    assert (got is view) if expect_view else (got is None)


def test_build_plan_view_copies_the_problem_and_floors_the_anchor():
    problem = SimpleNamespace(
        step_h=0.25,
        import_price=[0.3, 0.2],
        export_price=[0.1, 0.05],
        load_kwh=[0.4, 0.5],
        pv_kwh=[0.0, 1.0],
        soc0_kwh=2.5,
    )
    now = datetime(2030, 1, 10, 7, 41, 12, tzinfo=UTC)
    plan = object()
    view = build_plan_view(plan, problem, now)
    assert view.anchor == datetime(2030, 1, 10, 7, 30, tzinfo=UTC)
    assert view.anchor == quarter_floor(now)
    assert view.plan is plan and view.soc0_kwh == 2.5
    problem.import_price[0] = 9.0
    assert view.import_price == (0.3, 0.2)


def test_minimum_soc_forecast_follows_the_lp_floor_instant():
    reached = ANCHOR + timedelta(hours=2)
    coord = fake_coordinator(source="lp", view=make_view())
    coord.plan_projection.return_value = {
        "reserve_floor_reached_at": reached.isoformat(),
        "minutes_until_reserve_floor": 120,
        "reserve_floor_reason": None,
    }
    value = sensor_module._minimum_soc_forecast_value(coord)
    assert value == reached and value.tzinfo is not None
    attrs = sensor_module._minimum_soc_forecast_attributes(coord)
    assert attrs["minutes_until"] == 120
    assert attrs["reason"] is None
    assert attrs["plan_source"] == "lp" and attrs["basis"] == "lp_plan"


def test_minimum_soc_forecast_is_unknown_when_not_reached():
    coord = fake_coordinator(source="lp", view=make_view())
    coord.plan_projection.return_value = {
        "reserve_floor_reached_at": None,
        "minutes_until_reserve_floor": None,
        "reserve_floor_reason": "not_reached_within_horizon",
    }
    assert sensor_module._minimum_soc_forecast_value(coord) is None
    attrs = sensor_module._minimum_soc_forecast_attributes(coord)
    assert attrs["reason"] == "not_reached_within_horizon"
    assert attrs["minutes_until"] is None


def test_minimum_soc_forecast_is_unknown_without_a_projection():
    coord = fake_coordinator(source="lp", view=make_view())
    assert sensor_module._minimum_soc_forecast_value(coord) is None


def _economic_value_coord(*, lp: bool, net):
    coord = fake_coordinator(
        source="lp" if lp else "dp", view=make_view() if lp else None
    )
    coord.insight = SimpleNamespace(net_today=net)
    coord.economic_value.return_value = {
        "available": True,
        "state": 0.5,
        "today_accounting": {
            "realised_self_consumption_value_eur": 7.0,
            "realised_export_value_eur": 6.0,
            "realised_load_shifting_value_eur": 5.0,
            "realised_energy_value_eur": 4.0,
            "decomposition_unavailable_reason": None,
        },
    }
    return coord


def test_economic_value_realised_attributes_follow_the_lp_ledger():
    from custom_components.alpha_ems_manager.ems.insight.accounting import NetReturn

    net = NetReturn(1.2, 0.8, -0.1, 0.9, 2.8)
    attrs = sensor_module._economic_value_attributes(
        _economic_value_coord(lp=True, net=net)
    )
    assert attrs["basis"] == "lp_ledger"
    assert attrs["plan_source"] == "lp"
    assert attrs["realised_export_value_eur"] == 0.8
    assert attrs["realised_self_consumption_value_eur"] == 1.2
    # realized total = 1.2 + 0.8 - 0.1; the SoC revaluation (0.9) is excluded.
    assert attrs["realised_energy_value_eur"] == 1.9
    assert attrs["realised_load_shifting_value_eur"] is None
    assert (
        attrs["decomposition_unavailable_reason"]
        == "lp_basis_has_no_load_shifting_split"
    )


def test_economic_value_realised_attributes_are_none_without_lp_data():
    attrs = sensor_module._economic_value_attributes(
        _economic_value_coord(lp=True, net=None)
    )
    for name in (
        "realised_export_value_eur",
        "realised_self_consumption_value_eur",
        "realised_energy_value_eur",
        "realised_load_shifting_value_eur",
    ):
        assert attrs[name] is None


def test_economic_value_without_an_lp_view_keeps_the_prose_basis():
    from custom_components.alpha_ems_manager.ems.insight.accounting import NetReturn

    net = NetReturn(1.2, 0.8, -0.1, 0.9, 2.8)
    attrs = sensor_module._economic_value_attributes(
        _economic_value_coord(lp=False, net=net)
    )
    assert attrs["basis"] == sensor_module._ECONOMIC_VALUE_BASIS
    assert attrs["plan_source"] is None
    assert attrs["realised_export_value_eur"] == 6.0
    assert attrs["realised_self_consumption_value_eur"] == 7.0
    assert attrs["realised_load_shifting_value_eur"] == 5.0
    assert attrs["realised_energy_value_eur"] == 4.0


# --- battery_return under ems_lp (#540); invented data only -------------------

ROI_TODAY = date(2030, 1, 10)
_DP_MARK = {"available": False, "unavailable_reason": "dp_branch_used"}


def _sealed_day(
    day: date, realized: float, *, soc: float = 0.0, incomplete: float = 0.0
):
    from custom_components.alpha_ems_manager.ems_runner import SealedDay

    return SealedDay(
        date=day.isoformat(),
        import_saving_eur=realized,
        export_gain_eur=0.0,
        wear_eur=0.0,
        soc_adjust_eur=soc,
        total_eur=realized + soc,
        steps=96,
        incomplete_minutes=incomplete,
        complete=incomplete <= 0,
    )


def _roi_coord(
    steering: str, sealed, *, view=None, dp_total: float = 99.0, started=None
):
    coord = SimpleNamespace()
    coord.config = SimpleNamespace(
        battery_investment_require_configured=False,
        battery_investment_eur=600.0,
        battery_subsidy_eur=0.0,
        other_one_time_credit_eur=0.0,
        battery_investment_date=None,
    )
    coord.entry = SimpleNamespace(options={"steering": steering})
    net_return = SimpleNamespace(sealed_days=lambda: tuple(sealed))
    if started is not None:
        net_return.first_day_in_progress = started and not sealed
    coord.ems_shadow = SimpleNamespace(net_return=net_return)
    coord.lp_plan_view = lambda: view
    coord.display_plan_view = coord.lp_plan_view
    coord._lp_empty_reason = AlphaEmsCoordinator._lp_empty_reason.__get__(coord)
    coord._accounting_start = lambda today: None
    coord.lifetime_benefit = lambda today, since=None: {
        "cumulative_realised_benefit_eur": dp_total,
        "sealed_days": 0,
        "sealed_days_before_accounting_start": 0,
        "benefit_before_accounting_start_eur": 0.0,
    }
    coord._roi_provenance = lambda lifetime, today: {"dp_provenance": True}
    coord._seal_pass_report = lambda: {}
    coord._lp_ledger_days = AlphaEmsCoordinator._lp_ledger_days.__get__(coord)
    coord._battery_return_lp = AlphaEmsCoordinator._battery_return_lp.__get__(coord)
    return coord


def _roi(coord):
    return AlphaEmsCoordinator.battery_return(coord, ROI_TODAY)


def _three_days(**kw):
    return [
        _sealed_day(ROI_TODAY - timedelta(days=3), 1.0, **kw),
        _sealed_day(ROI_TODAY - timedelta(days=2), 2.0),
        _sealed_day(ROI_TODAY - timedelta(days=1), 3.0),
    ]


def test_lp_roi_sums_realised_sealed_days_to_one_percent():
    sealed = _three_days(soc=50.0)  # SoC revaluation must not enter the numerator
    out = _roi(_roi_coord("ems_lp", sealed))
    assert out["available"] is True
    assert out["cumulative_realised_benefit_eur"] == 6.0
    assert out["recovered_percent"] == 1.0
    assert out["basis"] == "lp_ledger" and out["plan_source"] == "lp"
    assert out["lp_sealed_days"] == 3 and out["lp_incomplete_days"] == 0
    assert out["lifetime_history_complete"] is True
    assert out["unsealed_past_days"] == 0


def test_dp_record_is_ignored_under_lp_and_used_under_dp():
    sealed = _three_days()
    lp = _roi(_roi_coord("ems_lp", sealed, dp_total=123.0))
    assert lp["cumulative_realised_benefit_eur"] == 6.0
    assert "dp_provenance" not in lp
    dp = _roi(_roi_coord("alphaess_own", sealed, dp_total=123.0))
    assert dp.get("dp_provenance") is True and "basis" not in dp


def test_lp_numerator_does_not_flip_when_the_plan_view_is_absent():
    sealed = _three_days()
    absent = _roi(_roi_coord("ems_lp", sealed, view=None))
    assert absent["recovered_percent"] == 1.0
    # A non-LP steering with an LP view present still uses the existing path.
    non_lp = _roi(_roi_coord("alphaess_own", sealed, view=make_view()))
    assert non_lp.get("dp_provenance") is True and "basis" not in non_lp


def test_lp_gap_day_makes_the_history_incomplete():
    sealed = [
        _sealed_day(ROI_TODAY - timedelta(days=4), 1.0),
        _sealed_day(ROI_TODAY - timedelta(days=2), 1.0),
    ]
    out = _roi(_roi_coord("ems_lp", sealed))
    assert out["lifetime_history_complete"] is False
    assert out["unsealed_days_in_accounting_period"] == 2  # day -3 and day -1
    assert out["unsealed_past_days"] == 1  # day -1 lies after the last sealed day


def test_lp_incomplete_day_is_counted_and_flags_history():
    sealed = _three_days(incomplete=15.0)
    out = _roi(_roi_coord("ems_lp", sealed))
    assert out["lp_incomplete_days"] == 1
    assert out["lifetime_history_complete"] is False


def test_lp_without_sealed_days_is_unavailable_no_history():
    out = _roi(_roi_coord("ems_lp", []))
    assert out["available"] is False
    assert out["unavailable_reason"] == "no_finalised_days"
    assert out["basis"] == "lp_ledger" and out["lp_sealed_days"] == 0


def test_lp_daily_delta_is_read_from_the_lp_sealed_days_ascending_and_bounded():
    sealed = [
        _sealed_day(ROI_TODAY - timedelta(days=offset), 1.0 + offset / 100, soc=9.0)
        for offset in range(45, 0, -1)
    ]
    sealed.reverse()  # newest first: the list must still come out ascending
    out = _roi(_roi_coord("ems_lp", sealed))
    rows = out["daily_delta_eur"]
    dates = [row["date"] for row in rows]
    assert len(rows) == 31 and dates == sorted(dates)
    assert out["daily_delta_through"] == "2030-01-09" == dates[-1]
    assert out["daily_delta_unit"] == "EUR"
    assert rows[-1] == {
        "date": "2030-01-09",
        "delta_eur": 1.01,
        "soc_adjust_eur": 9.0,
        "total_eur": 10.01,
        "sealed": True,
    }
    # the SoC revaluation never enters the per-day delta, it is only exposed
    assert out["daily_delta_basis"] == "realised_excluding_soc_revaluation"


def test_lp_daily_delta_sums_to_the_cumulative_figure_and_skips_gaps():
    sealed = [
        _sealed_day(ROI_TODAY - timedelta(days=4), 1.25),
        _sealed_day(ROI_TODAY - timedelta(days=2), 2.5),
    ]
    out = _roi(_roi_coord("ems_lp", sealed))
    rows = out["daily_delta_eur"]
    assert [row["date"] for row in rows] == ["2030-01-06", "2030-01-08"]
    assert sum(row["delta_eur"] for row in rows) == pytest.approx(
        out["cumulative_realised_benefit_eur"], abs=0.01
    )


# ---- battery_planned_power / battery_recommendation from the LP step (#532) ----


def _power_step(i: int, charge: float = 0.0, discharge: float = 0.0):
    return _sc_step(i, discharge=discharge, charge=charge)


def _power_view() -> LpPlanView:
    """Step 0 idle, step 1 charges 1.0 kWh AC, step 2 discharges 0.5 kWh AC."""
    steps = (
        _power_step(0),
        _power_step(1, charge=1.0),
        _power_step(2, discharge=0.5),
    )
    return LpPlanView(
        anchor=ANCHOR,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps, simultaneous_steps=()),
        import_price=(0.3,) * 3,
        export_price=(0.05,) * 3,
        load_kwh=(0.2,) * 3,
        pv_kwh=(0.0,) * 3,
        soc0_kwh=3.0,
    )


def _description(key: str):
    return next(d for d in sensor_module.SENSORS if d.key == key)


def _at(monkeypatch, moment: datetime) -> None:
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: moment)


def _dp_charging_plan(action: str = "discharge", power: float = -2.0):
    """A DP battery plan whose decision disagrees with the LP step."""
    decision = SimpleNamespace(
        decided=True,
        action=action,
        published_power_kw=power,
        reason="dp",
        request=SimpleNamespace(mode="discharge", power_kw=2.0),
        allowed_energy_ac_kwh=0.5,
        constraints=(),
        policy="p",
        policy_version=1,
    )
    return SimpleNamespace(decision=decision, state=None)


def test_lp_charging_step_wins_over_a_dp_discharge_decision(monkeypatch):
    coord = fake_coordinator(source="lp", view=_power_view())
    _at(monkeypatch, ANCHOR + timedelta(minutes=20))
    power = _description("battery_planned_power")
    assert power.value_fn(coord) == 4.0
    attrs = power.attributes_fn(coord)
    assert attrs["plan_source"] == "lp" and attrs["basis"] == "lp_plan"
    assert attrs["sign_convention"] == sensor_module._SIGN_CONVENTION
    assert "requested_mode" not in attrs and "policy" not in attrs


def test_lp_discharging_and_idle_steps(monkeypatch):
    coord = fake_coordinator(source="lp", view=_power_view())
    power = _description("battery_planned_power")
    _at(monkeypatch, ANCHOR + timedelta(minutes=31))
    assert power.value_fn(coord) == -2.0
    _at(monkeypatch, ANCHOR + timedelta(minutes=5))
    assert power.value_fn(coord) == 0.0
    # Outside the decided quarters there is no decision, so unknown.
    _at(monkeypatch, ANCHOR + timedelta(hours=9))
    assert power.value_fn(coord) is None
    _at(monkeypatch, ANCHOR - timedelta(minutes=3))
    assert power.value_fn(coord) is None


def test_planned_power_is_unknown_without_an_lp_plan(monkeypatch):
    """#637: the DP fallback is gone; no LP plan means unknown."""
    coord = fake_coordinator(source="dp", view=None)
    power = _description("battery_planned_power")
    assert power.value_fn(coord) is None
    attrs = power.attributes_fn(coord)
    assert attrs["basis"] == sensor_module._PLANNED_POWER_BASIS
    assert "requested_mode" not in attrs


def test_the_battery_sensor_vocabulary_is_unchanged():
    from custom_components.alpha_ems_manager.const import BATTERY_ACTION_OPTIONS

    assert BATTERY_ACTION_OPTIONS == ("hold", "charge", "discharge")
    power = _description("battery_planned_power")
    assert power.native_unit_of_measurement == "kW"


# ---- LP house-load series on expected_house_load_today/tomorrow (#542) ----


def _load_coord(view, *, source="lp"):
    coord = fake_coordinator(source=source, view=view)
    coord.today_forecast = SimpleNamespace(
        forecast_total_kwh=12.3,
        actual_so_far_kwh=1.0,
        forecast_remaining_kwh=11.3,
        adapted=False,
        adaptation_ratio=1.0,
    )
    coord.tomorrow_forecast = SimpleNamespace(
        available=True,
        total_kwh=14.5,
        source_days=5,
        day_type="weekday",
        day_type_pooled=False,
        windows_used=(),
        interval_count=96,
    )
    coord.confidence = None
    coord.ev_configured = False
    coord.data = {
        "today_baseline": SimpleNamespace(
            available=True,
            total_kwh=12.0,
            source_days=5,
            day_type="weekday",
            interval_count=96,
        )
    }
    return coord


def _load_view(anchor: datetime, steps: int, tz) -> LpPlanView:
    base = make_view(anchor)
    return LpPlanView(
        anchor=anchor,
        step_h=0.25,
        plan=SimpleNamespace(steps=()),
        import_price=(0.3,) * steps,
        export_price=(0.05,) * steps,
        load_kwh=tuple(0.1 + 0.001 * i for i in range(steps)),
        pv_kwh=(0.0,) * steps,
        soc0_kwh=base.soc0_kwh,
    )


@pytest.fixture
def local_clock(monkeypatch):
    """A fixed local 'now' of 2030-01-10 11:00 in a +1 zone."""
    from homeassistant.util import dt as dt_util

    tz = dt_util.get_time_zone("Europe/Amsterdam")
    original = dt_util.get_default_time_zone()
    dt_util.set_default_time_zone(tz)
    now = datetime(2030, 1, 10, 11, 0, tzinfo=tz)
    monkeypatch.setattr(dt_util, "now", lambda *a, **k: now)
    yield tz, now
    dt_util.set_default_time_zone(original)


def test_load_series_today_counts_the_remaining_local_quarters(local_clock):
    tz, now = local_clock
    view = _load_view(now.astimezone(UTC), 96 + 52, tz)
    attrs = sensor_module._today_attributes(_load_coord(view))
    # From 11:00 to local midnight: 52 quarters.
    assert len(attrs["lp_house_load_kw"]) == 52
    assert attrs["lp_house_load_total_kwh"] == pytest.approx(
        sum(view.load_kwh[:52]), abs=0.001
    )
    assert attrs["lp_house_load_kw"][0] == round(view.load_kwh[0] / 0.25, 3)
    assert attrs["plan_source"] == "lp"
    assert attrs["basis"] == "lp_plan"


def test_load_series_tomorrow_is_the_whole_next_day(local_clock):
    tz, now = local_clock
    view = _load_view(now.astimezone(UTC), 52 + 96, tz)
    attrs = sensor_module._tomorrow_attributes(_load_coord(view))
    assert len(attrs["lp_house_load_kw"]) == 96
    assert attrs["lp_house_load_total_kwh"] == pytest.approx(
        sum(view.load_kwh[52:]), abs=0.001
    )


def test_load_series_tomorrow_is_partial_when_the_horizon_ends(local_clock):
    tz, now = local_clock
    view = _load_view(now.astimezone(UTC), 52 + 40, tz)
    attrs = sensor_module._tomorrow_attributes(_load_coord(view))
    assert len(attrs["lp_house_load_kw"]) == 40


def test_load_series_follows_local_dates_on_a_dst_day(monkeypatch):
    from homeassistant.util import dt as dt_util

    tz = dt_util.get_time_zone("Europe/Amsterdam")
    original = dt_util.get_default_time_zone()
    dt_util.set_default_time_zone(tz)
    try:
        # 2030-03-31 is the spring-forward day: 92 local quarters.
        now = datetime(2030, 3, 31, 0, 0, tzinfo=tz)
        monkeypatch.setattr(dt_util, "now", lambda *a, **k: now)
        view = _load_view(now.astimezone(UTC), 92 + 96, tz)
        attrs = sensor_module._today_attributes(_load_coord(view))
        assert len(attrs["lp_house_load_kw"]) == 92
        tomorrow = sensor_module._tomorrow_attributes(_load_coord(view))
        assert len(tomorrow["lp_house_load_kw"]) == 96
    finally:
        dt_util.set_default_time_zone(original)


def test_state_stays_the_legacy_forecast_under_lp(local_clock):
    _tz, now = local_clock
    coord = _load_coord(_load_view(now.astimezone(UTC), 148, _tz))
    assert sensor_module._today_value(coord) == 12.3
    assert sensor_module._tomorrow_value(coord) == 14.5


def test_load_attributes_are_absent_without_an_lp_view(local_clock):
    coord = _load_coord(None, source="dp")
    for attrs in (
        sensor_module._today_attributes(coord),
        sensor_module._tomorrow_attributes(coord),
    ):
        assert not any(k.startswith("lp_") for k in attrs)
        assert "plan_source" not in attrs
        assert "basis" not in attrs
    assert "forecast_total_kwh" in sensor_module._today_attributes(coord)


def test_load_series_is_unrecorded_on_both_sensors():
    from custom_components.alpha_ems_manager.const import (
        SENSOR_EXPECTED_LOAD_TODAY,
        SENSOR_EXPECTED_LOAD_TOMORROW,
    )

    assert "lp_house_load_kw" in sensor_module.UNRECORDED_ATTRIBUTES
    by_key = {d.key: d for d in sensor_module.SENSORS}
    assert by_key[SENSOR_EXPECTED_LOAD_TODAY].unrecorded is True
    assert by_key[SENSOR_EXPECTED_LOAD_TOMORROW].unrecorded is True


# ---------------------------------------------------------------------------
# One instant format across the planning sensors (#543)
# ---------------------------------------------------------------------------

UTC_INSTANT = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?\+00:00$")
LOCAL_TZ = timezone(timedelta(hours=2))
INSTANT_KEYS = (
    "next_charge_projection_at",
    "next_charge_projection_end_at",
    "next_export_projection_at",
    "next_export_projection_end_at",
    "next_grid_purchase_at",
    "next_grid_purchase_end_at",
    "reserve_floor_reached_at",
)


def _local_targets(first: int, last: int, intent: str, cid: str) -> dict:
    """Campaign rows whose instants carry a +02:00 offset (the solver's zone)."""
    base = datetime(2030, 1, 10, 0, 0, tzinfo=LOCAL_TZ)
    rows = [
        {
            "start": (base + timedelta(minutes=15 * i)).isoformat(),
            "end": (base + timedelta(minutes=15 * (i + 1))).isoformat(),
            "not_executable": None,
        }
        for i in range(first, last + 1)
    ]
    return {
        "campaign_id": cid,
        "intent": intent,
        "window_start": rows[0]["start"],
        "quarter_schedule": rows,
    }


class FakeLimits:
    """The two conversions the projection needs, and nothing else."""

    capacity_kwh = 20.0

    def soc_for_energy(self, energy_kwh: float) -> float:
        return energy_kwh / self.capacity_kwh * 100.0


def interval(
    index: int,
    *,
    start: float,
    delta: float = 0.0,
    service: float = 0.0,
    action: str = "hold",
    charge_ac: float = 0.0,
    export: float = 0.0,
) -> EconomicInterval:
    """Return one solved interval with only the fields this feature reads."""
    return EconomicInterval(
        index=index,
        action=action,
        start_energy_dc_kwh=start,
        battery_delta_dc_kwh=delta,
        battery_charge_ac_kwh=charge_ac,
        battery_discharge_ac_kwh=0.0,
        grid_import_kwh=0.0,
        grid_export_kwh=export,
        pv_curtailed_kwh=0.0,
        cost_eur=0.0,
        import_price_eur_kwh=0.25,
        export_price_eur_kwh=0.08,
        run_start=False,
        battery_state_service_dc_kwh=service,
    )


def _assert_all_utc(payload: dict, keys=INSTANT_KEYS) -> None:
    for key in keys:
        assert payload[key] is not None, key
        assert UTC_INSTANT.match(payload[key]), (key, payload[key])


def test_dp_projection_instants_are_utc_with_offset():
    from custom_components.alpha_ems_manager.coordinator import plan_projection

    base = datetime(2030, 1, 10, 0, 0, tzinfo=LOCAL_TZ)
    intervals = (
        interval(0, start=7.0, delta=-3.0),
        interval(1, start=4.0, delta=-3.0),
        interval(2, start=2.0, delta=2.0, action="charge", charge_ac=2.0),
        interval(3, start=3.0, delta=-0.5),
    )
    targets = (
        _local_targets(2, 2, "grid_charge", "c1"),
        _local_targets(3, 3, "net_export", "e1"),
    )
    payload = plan_projection(
        intervals=intervals,
        plan_end_energy_dc_kwh=2.5,
        floor_energy_kwh=3.0,
        limits=FakeLimits(),
        targets=targets,
        moment=lambda i: base + timedelta(minutes=15 * i),
        now=base,
    )
    keys = tuple(k for k in INSTANT_KEYS if "grid_purchase" not in k)
    _assert_all_utc(payload, keys)
    # 00:30 at +02:00 is 22:30 UTC on the previous day.
    assert payload["next_charge_projection_at"] == "2030-01-09T22:30:00+00:00"


def test_lp_projection_instants_are_utc_with_offset():
    from custom_components.alpha_ems_manager.ems_plan_view import lp_plan_projection

    anchor = datetime(2030, 1, 10, 0, 0, tzinfo=LOCAL_TZ)
    view = LpPlanView(
        anchor=anchor,
        step_h=0.25,
        plan=SimpleNamespace(
            steps=tuple(
                SimpleNamespace(step=i, import_kwh=0.0, export_kwh=0.0, soc_kwh=s)
                for i, s in enumerate((6.0, 4.0, 2.0, 5.0))
            )
        ),
        import_price=(),
        export_price=(),
        load_kwh=(),
        pv_kwh=(),
        soc0_kwh=8.0,
    )
    targets = (
        _local_targets(3, 3, "grid_charge", "c1"),
        _local_targets(1, 1, "net_export", "e1"),
    )
    purchase = ((anchor + timedelta(minutes=45), anchor + timedelta(minutes=60)),)
    payload = lp_plan_projection(
        view, targets, FakeLimits(), 3.0, anchor, purchase_blocks=purchase
    )
    _assert_all_utc(payload)


def test_next_planned_action_starts_at_matches_the_projection_instant():
    start = datetime(2030, 1, 10, 2, 0, tzinfo=LOCAL_TZ)
    end = start + timedelta(minutes=30)
    coord = fake_coordinator(
        source="lp", view=make_view(), targets=[lp_charge_target(start, end)]
    )
    attrs = sensor_module._next_planned_action_attributes(coord)
    assert UTC_INSTANT.match(attrs["starts_at"]), attrs["starts_at"]
    assert UTC_INSTANT.match(attrs["ends_at"]), attrs["ends_at"]
    assert attrs["starts_at"] == "2030-01-10T00:00:00+00:00"
    # The campaign's projection instant goes through the same helper.
    from custom_components.alpha_ems_manager.ems_plan_view import iso_utc

    assert attrs["starts_at"] == iso_utc(start)


def test_iso_utc_handles_none_naive_and_foreign_offsets():
    from custom_components.alpha_ems_manager.ems_plan_view import iso_utc

    assert iso_utc(None) is None
    assert iso_utc(datetime(2030, 1, 1, 1, 0)) == "2030-01-01T01:00:00+00:00"
    assert (
        iso_utc(datetime(2030, 1, 1, 1, 0, tzinfo=LOCAL_TZ))
        == "2029-12-31T23:00:00+00:00"
    )


# --- economic_action under the LP (#534) ------------------------------------


def _row_step(i: int, **kw):
    base = {
        "step": i,
        "import_kwh": 0.0,
        "export_kwh": 0.0,
        "charge_ac_kwh": 0.0,
        "discharge_ac_kwh": 0.0,
        "curtailed_kwh": 0.0,
        "grid_charge_kwh": kw.get("charge_ac_kwh", 0.0),
        "soc_kwh": 3.0,
    }
    return SimpleNamespace(**{**base, **kw})


def _row_view(*steps) -> LpPlanView:
    n = len(steps)
    return LpPlanView(
        anchor=ANCHOR,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps, simultaneous_steps=()),
        import_price=(0.3,) * n,
        export_price=(0.05,) * n,
        load_kwh=(0.2,) * n,
        pv_kwh=(0.0,) * n,
        soc0_kwh=3.0,
    )


_ROW_CASES = {
    "charge": ({"charge_ac_kwh": 1.0, "import_kwh": 1.0}, ECONOMIC_ACTION_CHARGE),
    "export": (
        {"discharge_ac_kwh": 1.0, "export_kwh": 1.0},
        ECONOMIC_ACTION_EXPORT,
    ),
    # #2796/#4809: export below the discharge is partly house load, not a sale,
    # but the battery discharges, so it reads discharge (never idle).
    "export_below_discharge": (
        {"discharge_ac_kwh": 0.40, "export_kwh": 0.15},
        ECONOMIC_ACTION_DISCHARGE,
    ),
    # #4809: the 18:28 shape, export 1.16 kWh against battery 1.52 kWh.
    "export_below_discharge_1828": (
        {"discharge_ac_kwh": 1.52, "export_kwh": 1.16},
        ECONOMIC_ACTION_DISCHARGE,
    ),
    "export_equals_discharge": (
        {"discharge_ac_kwh": 0.40, "export_kwh": 0.40},
        ECONOMIC_ACTION_EXPORT,
    ),
    # Documented limitation: PV surplus is not distinguishable from row energies.
    "export_above_discharge": (
        {"discharge_ac_kwh": 0.40, "export_kwh": 0.60},
        ECONOMIC_ACTION_EXPORT,
    ),
    "export_below_minimum": (
        {"discharge_ac_kwh": 0.01, "export_kwh": 0.01},
        ECONOMIC_ACTION_IDLE,
    ),
    "curtail": ({"curtailed_kwh": 0.5}, "curtail_pv"),
    "hold": ({}, ECONOMIC_ACTION_IDLE),
    "self_consume": ({"discharge_ac_kwh": 0.5}, ECONOMIC_ACTION_IDLE),
}


@pytest.mark.parametrize("name", list(_ROW_CASES))
def test_economic_action_falls_back_to_the_current_lp_step(monkeypatch, name):
    kwargs, expected = _ROW_CASES[name]
    coord = fake_coordinator(source="lp", view=_row_view(_row_step(0, **kwargs)))
    monkeypatch.setattr(sensor_module, "_plan", lambda _c: None)
    _at(monkeypatch, ANCHOR + timedelta(minutes=5))
    value = sensor_module._economic_action_value(coord)
    assert value == expected
    assert value in ECONOMIC_ACTION_OPTIONS


@pytest.mark.parametrize(
    "kwargs",
    [
        {"discharge_ac_kwh": 1.52, "export_kwh": 1.16},
        {"discharge_ac_kwh": 0.40, "export_kwh": 0.40},
        {"discharge_ac_kwh": 1.0, "export_kwh": 1.0},
    ],
)
def test_economic_action_and_next_action_family_agree_and_steering_executes(
    monkeypatch, kwargs
):
    from custom_components.alpha_ems_manager import steering_status
    from custom_components.alpha_ems_manager.ems_plan_view import advice_action

    coord = fake_coordinator(source="lp", view=_row_view(_row_step(0, **kwargs)))
    monkeypatch.setattr(sensor_module, "_plan", lambda _c: None)
    _at(monkeypatch, ANCHOR + timedelta(minutes=5))
    row = sensor_module._lp_current_row(coord, coord.lp_plan_view())
    economic = sensor_module._economic_action_value(coord)
    next_family = advice_action(row.action)
    assert next_family == ECONOMIC_ACTION_DISCHARGE
    export_row = kwargs["export_kwh"] >= kwargs["discharge_ac_kwh"]
    assert economic == (ECONOMIC_ACTION_EXPORT if export_row else next_family)
    assert steering_status._executable_action(coord) is True


def test_every_row_action_maps_to_an_economic_option():
    from custom_components.alpha_ems_manager.ems.execution import translate

    actions = {getattr(translate, n) for n in dir(translate) if n.startswith("ACTION_")}
    assert actions <= set(sensor_module._LP_ROW_ACTION_TO_ECONOMIC)
    assert set(sensor_module._LP_ROW_ACTION_TO_ECONOMIC.values()) <= set(
        ECONOMIC_ACTION_OPTIONS
    )


def _exec_coord(
    *, quarter, admitted=None, report_intent=None, owned=False, power=None, step=None
):
    coord = fake_coordinator(
        source="lp", view=_row_view(step if step is not None else _row_step(0))
    )
    report = {
        "quarter": quarter,
        "admitted_plan": admitted or {},
        "ownership": {"state": "owned" if owned else "shadow"},
        "power": {"applied_kw": power},
    }
    if report_intent:
        report["intent"] = report_intent
    coord.data = {"control": {"mode": "active", "execution": report}}
    return coord


def _stale_coord(**kw):
    return _exec_coord(
        admitted={"intent": "grid_charge"}, report_intent="grid_charge", **kw
    )


def test_economic_action_ignores_a_stale_admitted_or_report_intent(monkeypatch):
    coord = _stale_coord(quarter={})
    monkeypatch.setattr(sensor_module, "_plan", lambda _c: None)
    _at(monkeypatch, ANCHOR + timedelta(minutes=5))
    assert sensor_module._executing_view(coord) == {}
    assert sensor_module._economic_action_value(coord) == ECONOMIC_ACTION_IDLE


def test_economic_action_hold_row_beats_a_stale_charge_quarter(monkeypatch):
    # Planned -0.355 kW with intent hold: the row is a hold, nothing runs.
    coord = _stale_coord(quarter={"intent": "grid_charge"}, owned=False, power=-0.355)
    monkeypatch.setattr(sensor_module, "_plan", lambda _c: None)
    _at(monkeypatch, ANCHOR + timedelta(minutes=5))
    assert sensor_module._economic_action_value(coord) == ECONOMIC_ACTION_IDLE
    attrs = sensor_module._economic_action_attributes(coord)
    assert attrs["owned"] is False


@pytest.mark.parametrize(
    ("intent", "kwargs", "expected"),
    [
        ("grid_charge", {}, ECONOMIC_ACTION_CHARGE),
        ("net_export", {}, ECONOMIC_ACTION_EXPORT),
    ],
)
def test_economic_action_follows_the_execution_view_over_the_lp_step(
    monkeypatch, intent, kwargs, expected
):
    # An owned command with applied power runs, so it wins over a hold row.
    coord = _exec_coord(quarter={"intent": intent}, owned=True, power=3.0)
    monkeypatch.setattr(sensor_module, "_plan", lambda _c: None)
    _at(monkeypatch, ANCHOR + timedelta(minutes=5))
    assert sensor_module._economic_action_value(coord) == expected
    attrs = sensor_module._economic_action_attributes(coord)
    assert attrs["owned"] is True and attrs["power_kw"] == 3.0


def test_economic_action_view_and_row_agree(monkeypatch):
    step = _row_step(0, charge_ac_kwh=1.0, import_kwh=1.0)
    coord = _exec_coord(
        quarter={"intent": "grid_charge"}, owned=False, power=None, step=step
    )
    monkeypatch.setattr(sensor_module, "_plan", lambda _c: None)
    _at(monkeypatch, ANCHOR + timedelta(minutes=5))
    assert sensor_module._economic_action_value(coord) == ECONOMIC_ACTION_CHARGE


@pytest.mark.parametrize(("owned", "power"), [(False, 3.0), (True, 0), (True, None)])
def test_economic_action_row_wins_when_no_owned_command_runs(monkeypatch, owned, power):
    coord = _exec_coord(quarter={"intent": "net_export"}, owned=owned, power=power)
    monkeypatch.setattr(sensor_module, "_plan", lambda _c: None)
    _at(monkeypatch, ANCHOR + timedelta(minutes=5))
    assert sensor_module._economic_action_value(coord) == ECONOMIC_ACTION_IDLE


def test_steering_status_ignores_a_stale_charge_intent(monkeypatch):
    from custom_components.alpha_ems_manager import steering_status as ss

    monkeypatch.setattr(sensor_module, "_plan", lambda _c: None)
    _at(monkeypatch, ANCHOR + timedelta(minutes=5))
    assert ss._executable_action(_stale_coord(quarter={})) is False
    running = _exec_coord(quarter={"intent": "grid_charge"}, owned=True, power=2.0)
    assert ss._executable_action(running) is True


def test_economic_action_attributes_carry_the_lp_meta(monkeypatch):
    coord = fake_coordinator(source="lp", view=_row_view(_row_step(0)))
    monkeypatch.setattr(sensor_module, "_plan", lambda _c: None)
    coord.economic_blocked_reason = "none"
    attrs = sensor_module._economic_action_attributes(coord)
    assert attrs["plan_source"] == "lp" and attrs["basis"] == "lp_plan"
    assert attrs["capability_action"] is None


@pytest.mark.parametrize(
    ("kwargs", "export_kw", "discharge_kw"),
    [
        ({"discharge_ac_kwh": 0.40, "export_kwh": 0.15}, 0.6, 1.6),
        ({"discharge_ac_kwh": 0.40, "export_kwh": 0.60}, 2.4, 1.6),
        ({"charge_ac_kwh": 1.0, "import_kwh": 1.0}, 0.0, 0.0),
    ],
)
def test_economic_action_attributes_show_export_and_discharge_apart(
    monkeypatch, kwargs, export_kw, discharge_kw
):
    coord = fake_coordinator(source="lp", view=_row_view(_row_step(0, **kwargs)))
    monkeypatch.setattr(sensor_module, "_plan", lambda _c: None)
    coord.economic_blocked_reason = "none"
    _at(monkeypatch, ANCHOR + timedelta(minutes=5))
    attrs = sensor_module._economic_action_attributes(coord)
    assert attrs["grid_export_kw"] == export_kw
    assert attrs["battery_discharge_kw"] == discharge_kw


def test_economic_action_without_an_lp_view_is_gated_and_untagged(monkeypatch):
    coord = fake_coordinator(source="dp", view=_row_view(_row_step(0)))
    monkeypatch.setattr(sensor_module, "_plan", lambda _c: None)
    assert sensor_module._economic_action_value(coord) is None
    attrs = sensor_module._economic_action_attributes(coord)
    assert attrs["plan_source"] is None
    assert "execution_blocked_reason" in attrs


# ---- State from the central expectation, legacy fallback (#1015) ----


def _expectation_view(anchor, *, with_components=True):
    from dataclasses import replace

    def day(total, base, comps):
        return SimpleNamespace(total_kwh=total, base_kwh=base, components_kwh=comps)

    comps = {"ev": 4.0, "boiler": 1.5} if with_components else {}
    expectation = SimpleNamespace(
        today=day(20.0 if with_components else 8.0, 8.0, comps),
        tomorrow=day(30.0 if with_components else 9.0, 9.0, comps),
    )
    return replace(_load_view(anchor, 148, None), expectation=expectation)


def test_state_is_the_expectation_total_with_source_lp(local_clock):
    _tz, now = local_clock
    coord = _load_coord(_expectation_view(now.astimezone(UTC)))
    # Measured so far today (1.0 in the fake) plus the remaining plan total.
    assert sensor_module._today_value(coord) == 21.0
    assert sensor_module._tomorrow_value(coord) == 30.0
    today = sensor_module._today_attributes(coord)
    tomorrow = sensor_module._tomorrow_attributes(coord)
    assert today["source"] == tomorrow["source"] == "lp"
    assert today["includes"] == ["base", "boiler", "ev"]
    assert today["components_kwh"] == {"ev": 4.0, "boiler": 1.5}
    # The lp_ attributes stay for one release.
    assert "lp_house_load_kw" in today


def test_expectation_state_works_without_flexible_loads(local_clock):
    _tz, now = local_clock
    view = _expectation_view(now.astimezone(UTC), with_components=False)
    coord = _load_coord(view)
    assert sensor_module._today_value(coord) == 9.0
    attrs = sensor_module._tomorrow_attributes(coord)
    assert attrs["includes"] == ["base"]
    assert attrs["components_kwh"] == {}


def test_state_falls_back_to_legacy_while_no_plan_exists(local_clock):
    coord = _load_coord(None, source="dp")
    assert sensor_module._today_value(coord) == 12.3
    assert sensor_module._tomorrow_value(coord) == 14.5
    assert sensor_module._today_attributes(coord)["source"] == "legacy_forecast"
    assert sensor_module._tomorrow_attributes(coord)["source"] == "legacy_forecast"


def test_state_falls_back_when_the_view_has_no_expectation(local_clock):
    _tz, now = local_clock
    coord = _load_coord(_load_view(now.astimezone(UTC), 148, _tz))
    assert sensor_module._today_attributes(coord)["source"] == "legacy_forecast"


def test_today_state_is_measured_plus_remaining_plan(local_clock):
    _tz, now = local_clock
    coord = _load_coord(_expectation_view(now.astimezone(UTC)))
    coord.today_forecast.actual_so_far_kwh = 7.25
    assert sensor_module._today_value(coord) == 27.25
    attrs = sensor_module._today_attributes(coord)
    assert attrs["plan_remaining_kwh"] == 20.0
    assert attrs["state_actual_so_far_kwh"] == 7.25
    assert "plan_remaining_kwh" not in sensor_module._tomorrow_attributes(coord)


def test_today_state_does_not_drop_between_cycles(local_clock):
    from dataclasses import replace

    _tz, now = local_clock
    coord = _load_coord(_expectation_view(now.astimezone(UTC)))
    coord.today_forecast.actual_so_far_kwh = 7.0
    first = sensor_module._today_value(coord)
    # One cycle later 2.5 kWh were consumed as planned: measured +2.5, plan -2.5.
    view = coord.lp_plan_view()
    later = replace(
        view,
        expectation=SimpleNamespace(
            today=SimpleNamespace(
                total_kwh=17.5, base_kwh=8.0, components_kwh={"ev": 4.0}
            ),
            tomorrow=view.expectation.tomorrow,
        ),
    )
    coord.lp_plan_view.side_effect = lambda: later
    coord.display_plan_view.side_effect = lambda: later
    coord.today_forecast.actual_so_far_kwh = 9.5
    assert sensor_module._today_value(coord) == first
    # Without a forecast the measured part is zero, never an error.
    coord.today_forecast = None
    assert sensor_module._today_value(coord) == 17.5


# ---- Total includes the EV, shares sum to the state (#1133) ----


def _with_measured(monkeypatch, total, ev, base=None):
    from custom_components.alpha_ems_manager.sensor_provider import HouseholdLoad

    monkeypatch.setattr(
        sensor_module,
        "household_load_today",
        lambda _c: HouseholdLoad(
            total_kwh=total, base_kwh=total - ev if base is None else base, ev_kwh=ev
        ),
    )
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.data_provider.measured.household_load_today",
        lambda _c: HouseholdLoad(
            total_kwh=total, base_kwh=total - ev if base is None else base, ev_kwh=ev
        ),
    )


def test_today_total_includes_measured_ev_and_shares_sum(local_clock, monkeypatch):
    _tz, now = local_clock
    coord = _load_coord(_expectation_view(now.astimezone(UTC)))
    _with_measured(monkeypatch, total=10.0, ev=3.0)
    state = sensor_module._today_value(coord)
    assert state == 30.0  # 10.0 measured (EV included) + 20.0 plan remainder
    attrs = sensor_module._today_attributes(coord)
    assert attrs["ev_kwh"] == 7.0  # 3.0 measured + 4.0 planned
    assert attrs["components"] == {"boiler": 1.5}
    assert attrs["base_kwh"] == 21.5
    assert attrs["base_kwh"] + attrs["ev_kwh"] + sum(
        attrs["components"].values()
    ) == pytest.approx(state)
    assert sensor_module._measured_so_far(coord) == 10.0
    actual = sensor_module._measured_attributes(coord)
    assert actual["includes_ev"] is True and actual["ev_kwh"] == 3.0
    assert actual["base_kwh"] == 7.0


def test_tomorrow_attributes_list_the_shares(local_clock):
    _tz, now = local_clock
    coord = _load_coord(_expectation_view(now.astimezone(UTC)))
    attrs = sensor_module._tomorrow_attributes(coord)
    assert attrs["base_kwh"] == 9.0 and attrs["ev_kwh"] == 4.0
    assert attrs["components"] == {"boiler": 1.5}


def test_legacy_state_is_measured_plus_the_remaining_forecast(local_clock, monkeypatch):
    coord = _load_coord(None, source="dp")
    _with_measured(monkeypatch, total=50.0, ev=10.0)
    assert sensor_module._today_value(coord) == 61.3
    _with_measured(monkeypatch, total=2.0, ev=0.0)
    assert sensor_module._today_value(coord) == 13.3
    assert sensor_module._today_attributes(coord)["source"] == "legacy_forecast"


# --- economic_value state under ems_lp (#1135); invented data only -----------


def _ev(coord):
    return AlphaEmsCoordinator.economic_value(
        coord, datetime(2030, 1, 10, 12, 0, tzinfo=UTC)
    )


def _ev_coord(steering: str, sealed, since=None):
    coord = _roi_coord(steering, sealed)
    coord._accounting_start = lambda today: since
    return coord


def test_economic_value_state_is_the_realised_net_of_the_lp_ledger():
    out = _ev(_ev_coord("ems_lp", _three_days(soc=50.0)))
    assert out["available"] is True
    assert out["state"] == 6.0  # SoC revaluation stays out, as in battery_roi
    assert out["unavailable_reason"] is None
    assert out["lp_sealed_days"] == 3


def test_economic_value_and_battery_return_read_the_same_ledger():
    coord = _ev_coord("ems_lp", _three_days(), since=ROI_TODAY - timedelta(days=2))
    state = _ev(coord)["state"]
    roi = _roi(coord)
    assert state == roi["cumulative_realised_benefit_eur"] == 5.0
    assert roi["recovered_percent"] == round(100.0 * state / 600.0, 2)


def test_economic_value_without_sealed_days_is_unknown_with_a_reason():
    out = _ev(_ev_coord("ems_lp", []))
    assert out["available"] is False and out["state"] is None
    assert out["unavailable_reason"] == "no_finalised_days"
    out = _ev(_ev_coord("ems_lp", _three_days(), since=ROI_TODAY))
    assert out["state"] is None
    assert out["unavailable_reason"] == "no_finalised_days_in_accounting_period"


def test_economic_value_outside_lp_steering_stays_unknown():
    out = _ev(_ev_coord("alphaess_own", _three_days()))
    assert out["state"] is None and out["unavailable_reason"]


def test_economic_value_sensor_state_follows_the_payload():
    coord = SimpleNamespace(
        economic_value=lambda: {"available": True, "state": 6.0},
    )
    assert sensor_module._economic_value_value(coord) == 6.0
    coord = SimpleNamespace(
        economic_value=lambda: {
            "available": False,
            "state": None,
            "unavailable_reason": "no_finalised_days",
        },
        lp_plan_view=lambda: make_view(),
        display_plan_view=lambda: make_view(),
        insight=None,
    )
    assert sensor_module._economic_value_value(coord) is None
    assert (
        sensor_module._economic_value_attributes(coord)["unavailable_reason"]
        == "no_finalised_days"
    )


@pytest.mark.parametrize(
    ("sealed_count", "started", "reason"),
    [
        (0, True, "first_day_in_progress"),
        (0, False, "no_finalised_days"),
        (1, True, None),
        (3, True, None),
    ],
)
def test_lp_ledger_figures_explain_the_empty_state_and_name_the_basis(
    sealed_count, started, reason
):
    sealed = _three_days()[:sealed_count]
    coord = _ev_coord("ems_lp", sealed)
    coord.ems_shadow.net_return.first_day_in_progress = started and not sealed
    roi = _roi(coord)
    value = _ev(coord)
    assert roi["basis"] == "lp_ledger"
    assert roi["sealed_days"] == sealed_count
    assert value["sealed_days"] == sealed_count
    assert roi["unavailable_reason"] == reason if not sealed else True
    assert value["unavailable_reason"] == reason
    assert roi["available"] is bool(sealed)
    assert (value["state"] is not None) is bool(sealed)
    if not sealed:
        assert value["state"] is None and roi["unavailable_reason"]


# --- reason once learned history exists (#2151) ------------------------------


@pytest.mark.parametrize("history", [True, False])
def test_lp_entry_points_pick_the_reason_by_learned_history(monkeypatch, history):
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.coordinator.learned_history_exists",
        lambda _coord: history,
    )
    expected = "sealing_pending" if history else "first_day_in_progress"
    coord = _roi_coord("ems_lp", [], started=True)
    assert _ev(coord)["unavailable_reason"] == expected
    assert _roi(coord)["unavailable_reason"] == expected


# ---- self_consume stretch and planned power (#2455, #2456) ----


def _sc_step(
    i: int,
    discharge: float = 0.0,
    charge: float = 0.0,
    imp: float = 0.0,
    exp: float = 0.0,
    grid_charge: float = 0.0,
):
    """A full step; ``discharge`` without export is a self_consume quarter."""
    return SimpleNamespace(
        step=i,
        import_kwh=imp,
        export_kwh=exp,
        charge_ac_kwh=charge,
        discharge_ac_kwh=discharge,
        pv_used_kwh=0.0,
        grid_charge_kwh=grid_charge,
        curtailed_kwh=0.0,
        spill_kwh=0.0,
        soc_kwh=3.0,
        stored_energy_value_eur_kwh=0.1,
    )


def _sc_view(discharges) -> LpPlanView:
    steps = tuple(_sc_step(i, d) for i, d in enumerate(discharges))
    n = len(steps)
    return LpPlanView(
        anchor=ANCHOR,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps, simultaneous_steps=()),
        import_price=(0.3,) * n,
        export_price=(0.05,) * n,
        load_kwh=(0.2,) * n,
        pv_kwh=(0.0,) * n,
        soc0_kwh=3.0,
    )


def _sc_coord(view, targets=()):
    coord = fake_coordinator(source="lp", view=view, targets=targets)
    coord.config = SimpleNamespace(allow_grid_charging=True)
    return coord


def test_next_planned_action_reports_the_next_self_consume_stretch(monkeypatch):
    # Quarters 2-3 and 5 discharge for own use; the stretch is 2-3 merged.
    view = _sc_view([0, 0, 0.1, 0.12, 0, 0.1, 0])
    coord = _sc_coord(view)
    _at(monkeypatch, ANCHOR + timedelta(minutes=5))
    assert sensor_module._next_planned_action_value(coord) == "discharge"
    attrs = sensor_module._next_planned_action_attributes(coord)
    assert attrs["starts_at"] == (ANCHOR + timedelta(minutes=30)).isoformat()
    assert attrs["ends_at"] == (ANCHOR + timedelta(minutes=60)).isoformat()
    assert attrs["planned_kwh"] == pytest.approx(0.22, abs=1e-3)
    assert attrs["plan_source"] == "lp"
    # No command was created for it.
    assert coord.execution_targets == ()


def _stretch_attrs(monkeypatch, view, wear=None, at=5):
    _at(monkeypatch, ANCHOR + timedelta(minutes=at))
    monkeypatch.setattr(sensor_module, "_applied_wear_rate_now", lambda c: wear)
    return sensor_module._next_planned_action_attributes(_sc_coord(view))


def test_self_consume_stretch_values_sum_per_quarter_prices(monkeypatch):
    prices = (0.3, 0.3, 0.2, 0.4, 0.3, 0.9)
    view = dataclasses.replace(_sc_view([0, 0, 0.1, 0.2, 0, 0.5]), import_price=prices)
    attrs = _stretch_attrs(monkeypatch, view)
    # Only the first contiguous stretch (quarters 2-3) counts.
    assert attrs["planned_kwh"] == pytest.approx(0.3)
    assert attrs["expected_value_eur"] == round(
        0.1 * 0.2 + 0.2 * 0.4, ECONOMIC_EUR_PRECISION
    )
    assert attrs["price_eur_kwh"] == pytest.approx(0.1 / 0.3, abs=1e-4)
    assert attrs["net_value_eur"] == attrs["expected_value_eur"]
    assert "no wear rate" in attrs["net_value_basis"]
    assert "first contiguous stretch only" in attrs["net_value_basis"]


def test_self_consume_stretch_net_value_subtracts_dc_wear(monkeypatch):
    view = _sc_view([0, 0, 0.1, 0.1, 0])
    steps = view.plan.steps
    steps[1].soc_kwh = 3.0
    steps[2].soc_kwh = 2.9
    steps[3].soc_kwh = 2.78
    attrs = _stretch_attrs(monkeypatch, view, wear=0.1)
    assert attrs["expected_value_eur"] == round(0.06, ECONOMIC_EUR_PRECISION)
    assert attrs["net_value_eur"] == round(0.06 - 0.1 * 0.22, ECONOMIC_EUR_PRECISION)
    assert "no wear rate" not in attrs["net_value_basis"]


def test_self_consume_stretch_of_hold_rows_has_zero_value(monkeypatch):
    view = _sc_view([0, 0, 0, 0])
    coord = _sc_coord(view)
    monkeypatch.setattr(sensor_module, "_financial_cap_active", lambda c: True)
    monkeypatch.setattr(sensor_module, "_applied_wear_rate_now", lambda c: 0.1)
    _at(monkeypatch, ANCHOR + timedelta(minutes=5))
    got = sensor_module._lp_next_self_consume(coord, view)
    assert got is not None
    attrs = got[1]
    assert attrs["expected_value_eur"] == 0
    assert attrs["net_value_eur"] == 0
    assert attrs["price_eur_kwh"] == pytest.approx(0.3)


def test_self_consume_stretch_with_short_price_list(monkeypatch):
    view = dataclasses.replace(_sc_view([0, 0.1, 0.1, 0.1]), import_price=(0.3, 0.2))
    attrs = _stretch_attrs(monkeypatch, view)
    assert attrs["expected_value_eur"] == round(0.02, ECONOMIC_EUR_PRECISION)


def test_next_planned_action_stretch_starts_now_in_a_self_consume_quarter(
    monkeypatch,
):
    view = _sc_view([0, 0.1, 0.1, 0])
    _at(monkeypatch, ANCHOR + timedelta(minutes=20))
    attrs = sensor_module._next_planned_action_attributes(_sc_coord(view))
    assert attrs["starts_at"] == (ANCHOR + timedelta(minutes=15)).isoformat()
    assert attrs["ends_at"] == (ANCHOR + timedelta(minutes=45)).isoformat()


def test_next_planned_action_is_idle_without_a_self_consume_quarter(monkeypatch):
    view = _sc_view([0.1, 0, 0, 0])  # the only self_consume quarter is past
    _at(monkeypatch, ANCHOR + timedelta(minutes=20))
    coord = _sc_coord(view)
    assert sensor_module._next_planned_action_value(coord) == ECONOMIC_ACTION_IDLE
    attrs = sensor_module._next_planned_action_attributes(coord)
    assert attrs["starts_at"] is None and attrs["planned_kwh"] is None


def test_an_earlier_command_target_wins_over_a_later_self_consume_stretch(
    monkeypatch,
):
    view = _sc_view([0, 0, 0, 0, 0.1, 0.1])
    start = ANCHOR + timedelta(minutes=15)
    target = lp_charge_target(start, start + timedelta(minutes=15))
    _at(monkeypatch, ANCHOR)
    coord = _sc_coord(view, targets=(target,))
    assert sensor_module._next_planned_action_value(coord) == ECONOMIC_ACTION_CHARGE
    # ...and an earlier self_consume stretch wins over a later target.
    view = _sc_view([0, 0.1, 0, 0, 0, 0])
    later = ANCHOR + timedelta(hours=1)
    target = lp_charge_target(later, later + timedelta(minutes=15))
    coord = _sc_coord(view, targets=(target,))
    assert sensor_module._next_planned_action_value(coord) == "discharge"
    assert coord.execution_targets == (target,)


def test_planned_power_state_is_the_decision_and_the_self_consume_is_an_estimate(
    monkeypatch,
):
    # 0.1 kWh in a quarter = 0.4 kW out; real lp_series_rows output is the source.
    view = _sc_view([0.1, 0, 0])
    coord = _sc_coord(view)
    # The execution decision of a self_consume quarter is a hold (0 kW).
    coord.ems_live.quarter_decisions = tuple(
        dataclasses.replace(d, action="hold", power_kw=0.0)
        for d in coord.ems_live.quarter_decisions
    )
    power = _description("battery_planned_power")
    _at(monkeypatch, ANCHOR + timedelta(minutes=5))
    from custom_components.alpha_ems_manager.ems_plan_view import lp_series_rows

    series = lp_series_rows(view, None)
    assert series[0]["action"] == "self_consume" and series[0]["battery_kw"] == -0.4
    assert power.value_fn(coord) == 0.0
    attrs = power.attributes_fn(coord)
    assert attrs["planned_power_kw"] == 0.0
    assert attrs["estimated_self_consume_kw"] == -0.4
    assert attrs["basis"] == "lp_plan"
    assert "not the plan" in attrs["estimated_self_consume_basis"]


def test_planned_power_of_a_hold_quarter_stays_zero_with_the_normal_basis(
    monkeypatch,
):
    view = _sc_view([0.1, 0, 0])
    coord = _sc_coord(view)
    power = _description("battery_planned_power")
    _at(monkeypatch, ANCHOR + timedelta(minutes=20))
    assert power.value_fn(coord) == 0.0
    attrs = power.attributes_fn(coord)
    assert attrs["planned_power_kw"] == 0.0
    assert attrs["basis"] == "lp_plan"
    assert attrs["estimated_self_consume_kw"] is None


# --- #3300: a row limited at the executed floor reaches the series sensor ----


class _TenKwhLimits:
    max_soc_percent = 100.0

    def soc_for_energy(self, energy_kwh: float) -> float:
        return 10.0 * energy_kwh

    def energy_for_soc(self, soc_percent: float) -> float:
        return soc_percent / 10.0


@pytest.mark.parametrize(
    ("emergency", "policy", "write"),
    [("off", 15.0, 41.0), ("on-not-raised", 15.0, 41.0), ("on-raised", 40.0, 60.0)],
)
def test_plan_series_sensor_limits_discharge_rows_at_the_executed_floor(
    monkeypatch, emergency, policy, write
):
    from custom_components.alpha_ems_manager.ems_plan_view import (
        HoldExecutionRecord,
    )

    floor = write / 10.0
    steps = [_sc_step(0)] + [_sc_step(i, discharge=0.2) for i in range(1, 5)]
    for step, soc in zip(
        steps,
        (floor + 0.9, floor + 0.7, floor + 0.5, floor + 0.3, floor + 0.1),
        strict=True,
    ):
        step.soc_kwh = soc
    view = dataclasses.replace(_custom_view(steps), soc0_kwh=floor + 0.1)
    coord = _sc_coord(view)
    coord.config = SimpleNamespace(
        allow_grid_charging=True, battery_max_discharge_kw=3.0
    )
    coord.hold_execution_record = HoldExecutionRecord(
        quarter_start=ANCHOR.isoformat(),
        decision="model_self_consume",
        reason="not_live",
    )
    # Policy floor and write floor differ: only the write floor limits.
    coord.battery_plan = SimpleNamespace(
        state=SimpleNamespace(limits=_TenKwhLimits()),
        reserve=SimpleNamespace(
            effective_min_soc_percent=policy,
            write_floor_percent=write,
            rounded_write_floor_percent=write,
        ),
    )
    coord.backup_reserve = None
    rows = sensor_module._lp_series(coord)
    assert len(rows) == 5
    prev = view.soc0_kwh
    for row in rows:
        assert row["soc_kwh"] >= floor - 2e-3
        assert row["soc_kwh"] - prev == pytest.approx(
            row["battery_kw"] * 0.25, abs=2e-3
        )
        prev = row["soc_kwh"]
    assert rows[1]["action"] == "self_consume"
    assert rows[1]["battery_kw"] == pytest.approx(-0.4, abs=2e-3)
    assert [(r["action"], r["battery_kw"]) for r in rows[2:]] == [("hold", 0.0)] * 3
    assert sensor_module._lp_plan_series_value(coord) == 5


# --- next_planned_action energy over the action's own quarters (#3630) -------


def _own_quarters_view():
    """Charge in 8 and 10 with a hold in 9, load and PV, losses, one export."""
    steps = [_sc_step(i) for i in range(16)]
    steps[8] = _sc_step(8, charge=1.0, imp=1.6, grid_charge=1.2)
    steps[9] = _sc_step(9, imp=0.3)
    steps[10] = _sc_step(10, charge=0.8, imp=1.1, grid_charge=0.9)
    steps[12] = _sc_step(12, discharge=1.5, exp=1.2)
    soc = {8: 3.9, 9: 3.9, 10: 4.6, 11: 4.6, 12: 3.2}
    prev = 3.0
    for i in range(16):
        prev = soc.get(i, prev)
        steps[i].soc_kwh = prev
    view = _custom_view(steps)
    return LpPlanView(
        **{
            **{f: getattr(view, f) for f in view.__dataclass_fields__},
            "import_price": tuple(0.20 + 0.01 * i for i in range(16)),
            "export_price": tuple(0.05 + 0.01 * i for i in range(16)),
            "pv_kwh": (0.4,) * 16,
            "load_kwh": (0.5,) * 16,
        }
    )


def _charge_target(first, quarters, kwh=16.6):
    start = ANCHOR + timedelta(hours=0.25 * first)
    return {
        **lp_charge_target(start, start + timedelta(minutes=15 * quarters), kwh),
        "battery_target_kwh": kwh,
    }


def test_charge_energy_and_value_come_from_the_action_quarters():
    from custom_components.alpha_ems_manager.ems_plan_view import lp_series_rows

    view = _own_quarters_view()
    target = _charge_target(8, 3)
    snapshot = dict(target)
    attrs = _attrs(view, target)
    steps = view.plan.steps
    grid = [s.grid_charge_kwh for s in steps[8:11] if s.grid_charge_kwh > 0]
    assert attrs["planned_kwh"] == round(sum(grid), 2) == 2.1
    assert attrs["expected_value_eur"] == round(
        -sum(view.import_price[i] * steps[i].grid_charge_kwh for i in (8, 10)), 4
    )
    assert attrs["net_value_eur"] == attrs["expected_value_eur"]
    # DC change: (3.9-3.0) + (4.6-3.9); losses make it differ from the AC energy.
    assert attrs["battery_kwh_dc"] == 1.6 < attrs["planned_kwh"]
    assert attrs["energy_basis"]
    # import_kw includes house load, so it is not the charge energy (AC-1/AC-6).
    rows = lp_series_rows(view, None)
    assert rows[8]["battery_kw"] * 0.25 == pytest.approx(steps[8].charge_ac_kwh)
    assert rows[8]["import_kw"] * 0.25 != pytest.approx(steps[8].grid_charge_kwh)
    assert target == snapshot  # the control target is not mutated (AC-5)
    assert target["battery_target_kwh"] == 16.6


def test_export_energy_value_and_net_come_from_the_action_quarters():
    view = _own_quarters_view()
    attrs = _attrs(view, _export_target(11, 3))
    steps = view.plan.steps
    assert attrs["planned_kwh"] == 1.2
    assert attrs["expected_value_eur"] == round(view.export_price[12] * 1.2, 4)
    cost = sensor_module._export_import_cost(view, 11, 14)
    assert attrs["net_value_eur"] == round(attrs["expected_value_eur"] - cost, 4)
    # DC out of the battery: 4.6 -> 3.2.
    assert attrs["battery_kwh_dc"] == 1.4
    assert steps[12].export_kwh == 1.2 and attrs["energy_basis"]


def test_action_without_a_matching_quarter_is_none_not_the_target_room():
    view = _own_quarters_view()
    attrs = _attrs(view, _charge_target(13, 1, 5.0))
    assert attrs["planned_kwh"] is None
    assert attrs["planned_kwh_reason"] == "no_planned_energy_in_window"
    assert attrs["expected_value_eur"] == 0.0
    assert "battery_kwh_dc" not in attrs


def test_idle_and_discharge_paths_keep_their_keys():
    coord = fake_coordinator(source="lp", view=_own_quarters_view(), targets=[])
    idle = sensor_module._lp_next_action(coord, coord.lp_plan_view())[1]
    assert set(idle) == {
        "starts_at",
        "ends_at",
        "planned_kwh",
        "price_eur_kwh",
        "expected_value_eur",
        "net_value_eur",
        "reason",
    }
    stretch = _sc_coord(_sc_view([0.1, 0, 0]))
    attrs = sensor_module._next_planned_action_attributes(stretch)
    assert "energy_basis" not in attrs and "battery_kwh_dc" not in attrs


def _no_ev_plan_view(anchor, remainder):
    from dataclasses import replace

    def day(total):
        return SimpleNamespace(total_kwh=total, base_kwh=total, components_kwh={})

    expectation = SimpleNamespace(today=day(remainder), tomorrow=day(9.0))
    return replace(_load_view(anchor, 148, None), expectation=expectation)


@pytest.mark.parametrize(
    ("total", "ev", "includes", "state", "base"),
    [
        (45.94, 36.79, ["base", "ev"], 66.18, 29.39),
        (9.15, 0.0, ["base"], 29.39, 29.39),
    ],
)
def test_today_includes_measured_ev_without_plan_ev(
    local_clock, monkeypatch, total, ev, includes, state, base
):
    _tz, now = local_clock
    coord = _load_coord(_no_ev_plan_view(now.astimezone(UTC), 20.24))
    _with_measured(monkeypatch, total=total, ev=ev)
    assert sensor_module._today_value(coord) == pytest.approx(state)
    attrs = sensor_module._today_attributes(coord)
    assert attrs["includes"] == includes
    assert attrs["measured_ev_so_far_kwh"] == ev
    assert attrs["ev_kwh"] == ev
    assert attrs["base_kwh"] == pytest.approx(base)
    assert attrs["state_actual_so_far_kwh"] + attrs[
        "plan_remaining_kwh"
    ] == pytest.approx(state)
    assert attrs["base_kwh"] + attrs["ev_kwh"] + sum(
        attrs["components"].values()
    ) == pytest.approx(state)
    tomorrow = sensor_module._tomorrow_attributes(coord)
    assert tomorrow["includes"] == ["base"]
    assert "measured_ev_so_far_kwh" not in tomorrow
