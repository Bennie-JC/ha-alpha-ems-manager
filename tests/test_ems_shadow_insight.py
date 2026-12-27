"""coordinator.insight is set from the shadow run; the LP still only shadows."""

from __future__ import annotations

import asyncio
import dataclasses
from types import SimpleNamespace

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.ems.insight.snapshot import build_snapshot
from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome
from custom_components.alpha_ems_manager.ems.tariffs.from_options import (
    options_from_config,
    prices_for_quarters,
)
from custom_components.alpha_ems_manager.ems_plan_view import lp_series_rows
from custom_components.alpha_ems_manager.storage import interval_start_utc

from .test_ems_shadow_runner import NOW, TZ, _coordinator, _view

#: Raw supplier import price of the synthetic view at quarter 40 of the day.
RAW_STEP0_IMPORT = 0.3 + 0.001 * (40 % 10)


def _step0_all_in_import() -> float:
    """Step-0 import price the runner publishes.

    An empty "tariff rules from" date means automatic rules, so the runner
    prices the synthetic market price (0.1 per quarter) all-in instead of
    passing the raw supplier price through. Derived here from the same rules.
    """
    start = interval_start_utc(NOW.date(), 40, TZ)
    opts = options_from_config(SimpleNamespace(tariff_rules_from=""))
    imp, _ = prices_for_quarters([0.1], [start], opts, TZ)
    return imp[0]


STEP0_IMPORT = _step0_all_in_import()


def _real_coordinator():
    coord = _coordinator(solver=lambda p, s: solve_plan(p, time_limit_s=s))
    coord.entry = SimpleNamespace(data={}, options={})
    coord.insight = build_snapshot(
        None,
        plan_start=None,
        step_h=0.25,
        import_price_now=None,
        export_price_now=None,
        active_strategy="off",
        fallback_reason=None,
        solve_time_ms=None,
        net_today_eur=None,
        net_month_eur=None,
    )
    return coord


def _run(coord):
    return asyncio.run(coord.ems_shadow.async_run(coord, NOW, _view()))


def test_initial_snapshot_has_no_plan_fields(
    setup_integration: MockConfigEntry,
):
    # Setup runs one refresh. Since #240 the strategy then follows the live
    # selector: the fixture has no legacy DP target, so it chose AlphaESS own
    # mode, shown as "native". "off" is only the value before any refresh (see
    # test_ems_runner_insight.py).
    snap = setup_integration.runtime_data.insight
    assert snap.active_strategy == "native"
    assert snap.plan_horizon_h is None and snap.plan_net_cost_eur is None
    assert snap.plan_terminal_value_eur is None


def test_run_sets_the_snapshot_from_the_plan_and_the_problem(monkeypatch):
    # The runner hands the battery's discharge efficiency and wear to the
    # explanation (#4055 compares the import price on the DC basis), so the
    # expected snapshot needs the very same two figures.
    seen: dict = {}
    real_build = ems_runner.build_snapshot

    def spy(*args, **kwargs):
        seen.update(kwargs)
        return real_build(*args, **kwargs)

    monkeypatch.setattr(ems_runner, "build_snapshot", spy)
    coord = _real_coordinator()
    outcome = _run(coord)
    assert outcome is not None and outcome.plan is not None
    snap = coord.insight
    quarter = ems_runner._quarter_floor(NOW)
    expected = build_snapshot(
        outcome.plan,
        plan_start=quarter,
        step_h=0.25,
        import_price_now=STEP0_IMPORT,
        export_price_now=0.05,
        active_strategy="native",
        # No live selector on this coordinator: a non-lp strategy always carries
        # a published reason (#770), here the catch-all one.
        fallback_reason="unknown_fallback",
        solve_time_ms=outcome.solve_ms,
        net_today_eur=None,
        net_month_eur=None,
        terminal_slope_eur_kwh=snap.plan_terminal_slope_eur_kwh,
        terminal_basis=snap.plan_terminal_basis,
        horizon_limit_reason=snap.plan_horizon_limit_reason,
        day2_pv_used=snap.plan_day2_pv_used,
        eta_discharge=seen["eta_discharge"],
        wear_eur_per_dc_kwh=seen["wear_eur_per_dc_kwh"],
    )
    assert snap == expected
    assert snap.plan_horizon_steps == len(outcome.plan.steps)
    assert snap.plan_horizon_limit_reason in {"none", "prices_short"}
    assert snap.plan_day2_pv_used is False
    # The two terminal fields reach the snapshot and agree with each other.
    assert snap.plan_terminal_basis is not None
    assert (snap.plan_terminal_slope_eur_kwh is None) == (
        snap.plan_terminal_basis.startswith("none")
    )
    # No DP anywhere: until the selector chooses the LP, the native mode runs.
    assert snap.active_strategy == "native"
    assert snap.solve_time_ms == outcome.solve_ms
    assert snap.fallback_reason == "unknown_fallback"
    assert snap.net_today_eur is None and snap.net_month_eur is None
    assert snap.plan_horizon_h is not None and snap.plan_horizon_h > 0
    # An existing insight sensor now has a state.
    assert sensor_module._ng_field("plan_horizon_h")(coord) == snap.plan_horizon_h
    assert sensor_module._ng_field("solve_time_ms")(coord) is not None


@pytest.mark.parametrize("status", ["idle", "no_solver", "timeout", "error"])
def test_a_run_without_a_plan_keeps_the_previous_snapshot(status):
    coord = _real_coordinator()
    previous = coord.insight
    runner = coord.ems_shadow

    def step(now, inputs):
        return PlannerOutcome(None, status, 1.0, None)

    runner.loop.step = step
    asyncio.run(runner.async_run(coord, NOW, _view()))
    assert coord.insight is previous


def test_a_raising_build_snapshot_keeps_the_snapshot_and_the_outcome(monkeypatch):
    coord = _real_coordinator()
    previous = coord.insight

    def boom(*args, **kwargs):
        raise RuntimeError("nope")

    monkeypatch.setattr(ems_runner, "build_snapshot", boom)
    outcome = _run(coord)
    assert coord.insight is previous
    assert outcome is not None and outcome.plan is not None
    assert coord.ems_shadow.last_outcome is outcome


def test_quarter_floor_is_defined_once():
    import inspect

    # The one definition lives in net_return; the runner only imports it.
    from custom_components.alpha_ems_manager import net_return

    assert inspect.getsource(net_return).count("def _quarter_floor(") == 1
    assert "def _quarter_floor(" not in inspect.getsource(ems_runner)


def test_last_plan_view_is_set_on_ok_and_kept_on_idle():
    coord = _real_coordinator()
    runner = coord.ems_shadow
    assert runner.last_plan_view is None
    outcome = _run(coord)
    view = runner.last_plan_view
    assert view is not None and view.plan is outcome.plan
    assert view.anchor == ems_runner._quarter_floor(NOW)
    assert view.import_price[0] == STEP0_IMPORT
    assert STEP0_IMPORT != RAW_STEP0_IMPORT

    runner.loop.step = lambda now, inputs: PlannerOutcome(None, "idle", 0.0, None)
    asyncio.run(runner.async_run(coord, NOW, _view()))
    assert runner.last_plan_view is view


@pytest.mark.parametrize("status", ["no_solver", "timeout", "error"])
def test_last_plan_view_stays_empty_without_an_ok_plan(status):
    coord = _real_coordinator()
    runner = coord.ems_shadow
    runner.loop.step = lambda now, inputs: PlannerOutcome(None, status, 1.0, None)
    asyncio.run(runner.async_run(coord, NOW, _view()))
    assert runner.last_plan_view is None


def test_plan_view_carries_the_cost_inputs_of_its_solve_and_keeps_the_plan():
    """Display only (#4527): the view gets wear and assessment; plan untouched."""
    coord = _real_coordinator()
    runner = coord.ems_shadow
    outcome = _run(coord)
    view = runner.last_plan_view
    assert view.plan is outcome.plan
    assert view.tariff_assessment is runner.tariff_assessment
    assert isinstance(view.wear_eur_per_ac_kwh, float)
    rows = lp_series_rows(view, None)
    assert rows and all("benefit_reason" in r for r in rows)


def test_wear_helper_is_dc_wear_over_the_discharge_efficiency():
    seg = SimpleNamespace(eta_discharge=0.8)
    battery = SimpleNamespace(
        wear_eur_per_dc_kwh=0.04, discharge_segments=lambda step_h: [seg]
    )
    problem = SimpleNamespace(battery=battery, step_h=0.25)
    assert ems_runner._wear_eur_per_ac_kwh(problem) == pytest.approx(0.05)
    battery.discharge_segments = lambda step_h: []
    assert ems_runner._wear_eur_per_ac_kwh(problem) == pytest.approx(0.04)


def _run_recording(strip_view_fields: bool):
    """One real run; optionally the view fields are never set (the 'before')."""
    from dataclasses import replace as real_replace
    from unittest.mock import MagicMock, patch

    from custom_components.alpha_ems_manager.ems_plan_view import LpPlanView

    writes = MagicMock()
    coord = _coordinator(
        solver=lambda p, s: solve_plan(p, time_limit_s=s), writes=writes
    )
    coord.entry = SimpleNamespace(data={}, options={})
    coord.insight = _real_coordinator().insight

    def maybe_replace(obj, **kw):
        if strip_view_fields and isinstance(obj, LpPlanView):
            return obj
        return real_replace(obj, **kw)

    with patch.object(ems_runner, "replace", maybe_replace):
        outcome = _run(coord)
    return coord, outcome, writes


def test_view_fields_change_nothing_but_the_view():
    """Same inputs with and without the view fields: plan, intent, calls equal."""
    before, out_before, writes_before = _run_recording(strip_view_fields=True)
    after, out_after, writes_after = _run_recording(strip_view_fields=False)
    view_before = before.ems_shadow.last_plan_view
    view_after = after.ems_shadow.last_plan_view
    assert view_before.wear_eur_per_ac_kwh is None
    assert view_after.wear_eur_per_ac_kwh is not None
    assert view_after.plan is out_after.plan
    assert view_before.plan is out_before.plan
    assert out_after.plan.steps == out_before.plan.steps
    assert out_after.status == out_before.status
    assert writes_after.mock_calls == writes_before.mock_calls
    assert getattr(after, "decision_explanation", None) == getattr(
        before, "decision_explanation", None
    )
    # nothing but the two display fields differs between the views
    stripped = dataclasses.replace(
        view_after, wear_eur_per_ac_kwh=None, tariff_assessment=None
    )
    assert stripped.plan is view_after.plan
    assert stripped.import_price == view_before.import_price
    assert stripped.soc0_kwh == view_before.soc0_kwh
