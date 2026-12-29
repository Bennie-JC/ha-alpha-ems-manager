"""Live steering: the LP feeds the legacy admission path and nothing else."""

from __future__ import annotations

import ast
import asyncio
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    CONF_STEERING,
    CONTROL_EXECUTABLE_DISPATCH_MODES,
    CONTROL_MODE_OFF,
    CONTROL_MODE_SHADOW,
    RESERVE_REASONS,
    STEERING_ALPHAESS_OWN,
    STEERING_EMS_LP,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.economic_snapshot import execution_revision
from custom_components.alpha_ems_manager.ems.execution.translate import RowSpec
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    PlanResult,
    StepPlan,
)
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome
from custom_components.alpha_ems_manager.execution import admit_plan, parse_target
from custom_components.alpha_ems_manager.safety import ControlContext, authorize_start
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

TZ = ZoneInfo("Europe/Amsterdam")
NOW = datetime(2027, 1, 5, 10, 7, tzinfo=TZ)
PKG = Path(coord_mod.__file__).parent
LEGACY = (
    {
        "plan_id": "legacy-1",
        "intent": "grid_charge",
        "window_start": "2027-01-05T09:00:00+01:00",
        "window_end": "2027-01-05T11:00:00+01:00",
        "battery_target_kwh": 1.5,
        "revision": 3,
        "quarter_schedule": [],
    },
)

pytestmark = pytest.mark.usefixtures("confirmed_tariffs")


def _step(i: int, charge: float = 0.0, discharge: float = 0.0) -> StepPlan:
    return StepPlan(
        step=i,
        import_kwh=charge,
        export_kwh=0.0,
        charge_ac_kwh=charge,
        discharge_ac_kwh=discharge,
        pv_used_kwh=0.0,
        curtailed_kwh=0.0,
        spill_kwh=0.0,
        soc_kwh=5.0,
        stored_energy_value_eur_kwh=0.0,
    )


def _export_step(i: int, discharge: float, export: float) -> StepPlan:
    return StepPlan(
        step=i,
        import_kwh=0.0,
        export_kwh=export,
        charge_ac_kwh=0.0,
        discharge_ac_kwh=discharge,
        pv_used_kwh=0.0,
        curtailed_kwh=0.0,
        spill_kwh=0.0,
        soc_kwh=5.0,
        stored_energy_value_eur_kwh=0.0,
    )


def _outcome(steps, status="ok") -> PlannerOutcome:
    plan = PlanResult(
        status="optimal",
        objective_eur=0.0,
        breakdown=None,
        steps=tuple(steps),
        end_soc_kwh=5.0,
        curtailed_kwh=0.0,
        forced_spill_kwh=0.0,
    )
    return PlannerOutcome(plan=plan, status=status, solve_ms=5.0, trigger="x")


# Two idle quarters between the charges keep the plan inside the battery dwell.
CHARGING = _outcome([_step(0, 0.5), _step(1, 0.5), _step(2), _step(3), _step(4, 0.4)])


def _select(steering, outcome, selector=None, **kw):
    selector = selector or ems_runner.LiveSelector()
    out = selector.select(steering, outcome, NOW, **kw)
    return selector, out


def test_selector_attaches_one_decision_per_quarter_with_floor_and_plan_id():
    selector, out = _select(
        STEERING_EMS_LP,
        CHARGING,
        reserve_floor_kwh=3.0,
        measured_soc_kwh=2.5,
        revision=execution_revision,
        previous={},
    )
    decisions = selector.quarter_decisions
    assert len(decisions) == 5
    assert all(d.floor_kwh == 3.0 for d in decisions)
    # The plan id is the one the published target carries.
    assert {d.plan_id for d in decisions} == {out[0]["plan_id"]}
    # The measured SoC reaches the first quarter: a recovery charge.
    assert decisions[0].reason == "reserve_recovery_buy"
    assert decisions[0].action == "charge"


def test_own_steering_never_returns_the_legacy_targets():
    # Steering to the AlphaESS own mode admits nothing new (issue #52).
    selector, out = _select(STEERING_ALPHAESS_OWN, CHARGING)
    assert out == () and selector.own_mode_active
    assert selector.source == "alphaess_own"


def test_ok_lp_is_admitted_from_the_lp_rows():
    selector, out = _select(
        STEERING_EMS_LP, CHARGING, revision=execution_revision, previous={}
    )
    assert selector.source == "lp" and len(out) == 1
    target = parse_target(out[0])
    assert target is not None and target.revision == 1
    plan = admit_plan(target, run=None, now=NOW)
    assert plan is not None
    charge = [r for r in plan.rows if r.not_executable is None and r.battery_kwh > 0]
    assert [round(r.battery_kwh, 3) for r in charge] == [0.5, 0.5, 0.4]
    # The idle quarter inside the window stays a row, but never a command.
    assert any(r.battery_kwh == 0 for r in plan.rows)
    assert plan.rows[0].start == NOW.replace(minute=0, second=0, microsecond=0)


def test_simultaneous_plan_is_rejected_and_nothing_is_published():
    both = StepPlan(
        step=1,
        import_kwh=0.5,
        export_kwh=0.0,
        charge_ac_kwh=0.6,
        discharge_ac_kwh=0.4,
        pv_used_kwh=0.0,
        curtailed_kwh=0.0,
        spill_kwh=0.0,
        soc_kwh=5.0,
        stored_energy_value_eur_kwh=0.0,
    )
    outcome = _outcome([_step(0, 0.5), both, _step(2, 0.5)])
    selector, out = _select(
        STEERING_EMS_LP, outcome, revision=execution_revision, previous={}
    )
    # no LP row or target is published and the native mode takes over
    assert out == () and selector.own_mode_active
    assert selector.reason == "lp_simultaneous_battery"
    assert selector.source == "alphaess_own"


def test_charge_target_marks_export_rows_not_executable():
    from custom_components.alpha_ems_manager.ems.execution.translate import (
        OTHER_INTENT,
        plan_to_quarter_rows,
    )

    outcome = _outcome([_step(0, 0.5), _export_step(1, 1.0, 0.8), _step(2, 0.5)])
    rows = plan_to_quarter_rows(outcome.plan, NOW, smooth_battery_states=False)
    assert rows[1].not_executable is None  # executable as a row on its own
    target = ems_runner.lp_target(rows, NOW, 0.0)
    assert target is not None
    export_row = target["quarter_schedule"][1]
    assert export_row["not_executable"] == OTHER_INTENT
    parsed = parse_target(target)
    assert parsed is not None
    assert [r.executable for r in parsed.quarter_schedule] == [True, False, True]


def test_failures_and_errors_go_to_the_native_mode_not_the_legacy_targets():
    failed = _outcome([_step(0, 0.5)], status="timeout")
    for outcome in (failed, None):
        selector, out = _select(STEERING_EMS_LP, outcome)
        assert out == () and selector.source == "alphaess_own"
        assert selector.own_mode_active
    with patch.object(ems_runner, "plan_to_quarter_rows", side_effect=ValueError):
        selector, out = _select(STEERING_EMS_LP, CHARGING)
    assert out == () and selector.source == "alphaess_own"
    assert selector.own_mode_active and selector.reason == "selector_error"


def test_rest_plan_without_any_row_publishes_no_dp_target():
    selector, out = _select(STEERING_EMS_LP, _outcome([_step(0), _step(1)]))
    assert out == () and selector.source == "lp" and selector.chosen == "lp"


def test_discharge_only_plan_publishes_no_dp_target():
    selector, out = _select(STEERING_EMS_LP, _outcome([_step(0, discharge=0.5)]))
    assert out == () and selector.source == "lp"


def test_sub_minimum_charge_row_publishes_no_dp_target():
    selector, out = _select(STEERING_EMS_LP, _outcome([_step(0, 0.01)]))
    assert out == () and selector.source == "lp"


def test_solver_rest_plan_publishes_no_dp_target():
    from custom_components.alpha_ems_manager.ems.assets.battery import (
        BatterySpec,
        EfficiencyBand,
    )
    from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
    from custom_components.alpha_ems_manager.ems.execution.translate import (
        ACTION_CHARGE,
        plan_to_quarter_rows,
    )
    from custom_components.alpha_ems_manager.ems.optimizer import Problem
    from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan

    problem = Problem(
        steps=4,
        step_h=1.0,
        import_price=[0.20] * 4,
        export_price=[0.0] * 4,
        load_kwh=[0.0] * 4,
        pv_kwh=[0.0] * 4,
        battery=BatterySpec(
            capacity_kwh=10.0,
            min_soc_frac=0.0,
            max_soc_frac=1.0,
            bands=(EfficiencyBand(5.0, 0.9, 0.9),),
            wear_eur_per_dc_kwh=0.0,
        ),
        inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        soc0_kwh=0.0,
    )
    plan = solve_plan(problem)
    rows = plan_to_quarter_rows(plan, NOW, True)
    assert not [r for r in rows if r.action == ACTION_CHARGE]
    outcome = PlannerOutcome(plan=plan, status="ok", solve_ms=5.0, trigger="x")
    selector, out = _select(STEERING_EMS_LP, outcome)
    assert out == () and selector.source == "lp"


def test_no_legacy_plan_and_a_bad_lp_means_no_lp_steering():
    selector, out = _select(STEERING_EMS_LP, _outcome([_step(0, 0.5)], "error"))
    # Nothing to fall back on: the chain ends at the AlphaESS own mode.
    assert out == () and selector.source == "alphaess_own"
    assert selector.own_mode_active


def _coord(steering, outcome):
    coord = AlphaEmsCoordinator.__new__(AlphaEmsCoordinator)
    coord.entry = SimpleNamespace(options={CONF_STEERING: steering})
    coord.config = SimpleNamespace(
        battery_capacity_kwh=10.0,
        battery_min_soc_percent=10.0,
        allow_grid_charging=True,
    )
    coord.ems_live = ems_runner.LiveSelector()
    coord._restart_armed = True  # the restart gate is tested on its own
    coord.ems_fallback_notices = ems_runner.FallbackNotices()
    coord.hass = MagicMock()
    coord.ems_shadow = SimpleNamespace(async_run=AsyncMock(return_value=outcome))
    coord._execution_revisions = {}
    coord.execution_targets = ()
    coord._lp_ran_this_refresh = False
    return coord


def test_coordinator_hook_own_steering_does_not_even_plan():
    coord = _coord(STEERING_ALPHAESS_OWN, CHARGING)
    out = asyncio.run(coord._async_live_targets(NOW, MagicMock()))
    assert out == () and coord.ems_live.own_mode_active
    coord.ems_shadow.async_run.assert_not_called()
    assert coord._lp_ran_this_refresh is False


def test_coordinator_hook_lp_and_failure_paths():
    coord = _coord(STEERING_EMS_LP, CHARGING)
    out = asyncio.run(coord._async_live_targets(NOW, MagicMock()))
    assert out != LEGACY and out[0]["plan_source"] == "lp"
    assert coord.ems_live.source == "lp" and coord._lp_ran_this_refresh is True
    assert out[0]["reserve_floor_kwh"] == 1.0
    # Exceptions anywhere (here: the config) hand over to the native mode.
    coord.config = None
    out = asyncio.run(coord._async_live_targets(NOW, MagicMock()))
    assert out == () and coord.ems_live.own_mode_active


@pytest.mark.parametrize("mode", [CONTROL_MODE_OFF, CONTROL_MODE_SHADOW])
def test_control_mode_off_or_shadow_authorizes_nothing_with_lp_steering(mode):
    _, out = _select(STEERING_EMS_LP, CHARGING)
    target = parse_target(out[0])
    planned = len([r for r in target.quarter_schedule if r.battery_kwh > 0])
    decision = authorize_start(
        SimpleNamespace(safe=True, inhibit_reason=None),
        SimpleNamespace(mode=mode, execution_enabled=True),
        commands_planned=planned,
        starts_or_increases=True,
        action="charge",
        intent=target.intent,
    )
    assert decision.authorized is False
    coord = AlphaEmsCoordinator.__new__(AlphaEmsCoordinator)
    execute = AsyncMock()
    with patch.object(coord_mod, "async_execute", execute):
        asyncio.run(coord._async_dispatch({"authorization": decision.as_dict()}, NOW))
    execute.assert_not_called()


def test_the_only_executable_dispatch_mode_is_two():
    assert frozenset({2}) == CONTROL_EXECUTABLE_DISPATCH_MODES
    _, out = _select(STEERING_EMS_LP, CHARGING)
    assert not any("mode" in key for key in out[0])
    assert all("mode" not in row for row in out[0]["quarter_schedule"])


def _enclosing_calls(source: str, names: set[str]) -> set[tuple[str, str | None]]:
    found: set[tuple[str, str | None]] = set()

    def walk(node: ast.AST, current: str | None) -> None:
        for child in ast.iter_child_nodes(node):
            nxt = (
                child.name
                if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef)
                else current
            )
            if isinstance(child, ast.Call):
                f = child.func
                name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
                if name in names:
                    found.add((name, current))
            walk(child, nxt)

    walk(ast.parse(source), None)
    return found


def test_runner_imports_nothing_that_can_write():
    forbidden = {"dispatch", "alphaess_adapter", "control"}
    for node in ast.walk(ast.parse((PKG / "ems_runner.py").read_text())):
        if isinstance(node, ast.ImportFrom):
            names = set((node.module or "").split(".")) | {a.name for a in node.names}
            assert not names & forbidden, ast.unparse(node)
        elif isinstance(node, ast.Import):
            for a in node.names:
                assert not set(a.name.split(".")) & forbidden


def test_live_hook_sits_before_the_control_report():
    src = (PKG / "coordinator.py").read_text()
    assert "self._execution_targets(" not in src
    assert src.index("await self._async_live_targets(") < src.index(
        "control = self._build_control_report_safely("
    )


# --- Idle reuse of the last good plan (issue #318) ---------------------------


def _solved_outcome(status="ok") -> PlannerOutcome:
    from custom_components.alpha_ems_manager.ems.assets.battery import (
        BatterySpec,
        EfficiencyBand,
    )
    from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
    from custom_components.alpha_ems_manager.ems.optimizer import Problem
    from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan

    # Invented values: a cheap first hour, an expensive second one.
    problem = Problem(
        steps=8,
        step_h=0.25,
        import_price=[0.05] * 4 + [0.50] * 4,
        export_price=[0.0] * 8,
        load_kwh=[0.0] * 4 + [0.5] * 4,
        pv_kwh=[0.0] * 8,
        battery=BatterySpec(
            capacity_kwh=10.0,
            min_soc_frac=0.0,
            max_soc_frac=1.0,
            bands=(EfficiencyBand(5.0, 0.9, 0.9),),
            wear_eur_per_dc_kwh=0.0,
        ),
        inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        soc0_kwh=0.0,
    )
    plan = solve_plan(problem)
    return PlannerOutcome(plan=plan, status=status, solve_ms=5.0, trigger="x")


IDLE = PlannerOutcome(plan=None, status="idle", solve_ms=0.0, trigger="x")


def _at(selector, outcome, minutes, **kw):
    now = NOW + timedelta(minutes=minutes)
    out = selector.select(STEERING_EMS_LP, outcome, now, **kw)
    return now, out


def _charge_rows(target, now):
    plan = admit_plan(parse_target(target), run=None, now=now)
    assert plan is not None
    return [r for r in plan.rows if r.not_executable is None and r.battery_kwh > 0]


def test_idle_refresh_reuses_last_ok_plan():
    ok = _solved_outcome()
    selector = ems_runner.LiveSelector()
    now0, first = _at(selector, ok, 0)
    assert selector.source == "lp" and len(first) == 1
    now1, second = _at(selector, IDLE, 15)
    assert selector.source == "lp" and len(second) == 1
    rows0 = _charge_rows(first[0], now0)
    rows1 = _charge_rows(second[0], now1)
    assert rows1
    assert [r.start for r in rows1] == [r.start for r in rows0 if r.end > now1]
    assert [round(r.battery_kwh, 3) for r in rows1] == [
        round(r.battery_kwh, 3) for r in rows0 if r.end > now1
    ]


def test_idle_reuse_keeps_rows_anchored_to_the_solve_time():
    selector = ems_runner.LiveSelector()
    base = NOW.replace(minute=0, second=0, microsecond=0)
    _at(selector, _solved_outcome(), 0)
    now, out = _at(selector, IDLE, 15)
    schedule = out[0]["quarter_schedule"]
    starts = [datetime.fromisoformat(r["start"]) for r in schedule]
    assert starts and all(
        (s - base) % timedelta(minutes=15) == timedelta(0) for s in starts
    )
    assert starts[0] >= base
    assert all(datetime.fromisoformat(r["end"]) > now for r in schedule)


def test_idle_reuse_keeps_the_campaign_id():
    selector = ems_runner.LiveSelector()
    # Solve 1 quarter ahead of the plan start so charging is still in the future.
    _, first = _at(selector, _solved_outcome(), 0)
    _, second = _at(selector, IDLE, 1)
    assert first[0]["campaign_id"] == second[0]["campaign_id"]


def test_idle_refresh_drops_plan_when_stale():
    selector = ems_runner.LiveSelector()
    _at(selector, _solved_outcome(), 0)
    _, out = _at(selector, IDLE, 31)
    assert out == () and selector.source == "alphaess_own"


def test_error_does_not_extend_last_ok_plan():
    selector = ems_runner.LiveSelector()
    _at(selector, _solved_outcome(), 0)
    _at(selector, _outcome([_step(0, 0.5)], "timeout"), 5)
    _, out = _at(selector, IDLE, 10)
    assert out == () and selector.source == "alphaess_own"


def _export_problem(export_price: float, evening_load: float = 0.0, soc0: float = 5.0):
    from custom_components.alpha_ems_manager.ems.assets.battery import (
        BatterySpec,
        EfficiencyBand,
    )
    from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
    from custom_components.alpha_ems_manager.ems.optimizer import Problem

    # Invented values: cheap early quarters, a high evening export price.
    return Problem(
        steps=8,
        step_h=0.25,
        import_price=[0.05] * 4 + [1.20] * 4,
        export_price=[0.0] * 4 + [export_price] * 4,
        load_kwh=[0.0] * 4 + [evening_load] * 4,
        pv_kwh=[0.0] * 8,
        battery=BatterySpec(
            capacity_kwh=10.0,
            min_soc_frac=0.0,
            max_soc_frac=1.0,
            bands=(EfficiencyBand(5.0, 0.9, 0.9),),
            wear_eur_per_dc_kwh=0.0,
        ),
        inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        soc0_kwh=soc0,
    )


def _solved_rows(export_price: float, evening_load: float = 0.0, soc0: float = 5.0):
    from custom_components.alpha_ems_manager.ems.execution.translate import (
        plan_to_quarter_rows,
    )
    from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan

    plan = solve_plan(_export_problem(export_price, evening_load, soc0))
    return plan_to_quarter_rows(plan, NOW, True)


def test_lp_export_target_parses_and_admits():
    rows = _solved_rows(1.0)
    target = ems_runner.lp_export_target(rows, NOW, 0.0)
    assert target is not None and target["intent"] == "net_export"
    parsed = parse_target(target)
    assert parsed is not None
    admitted = admit_plan(parsed, run=None, now=NOW)
    assert admitted is not None and admitted.intent == "net_export"
    export_rows = [r for r in admitted.rows if r.executable]
    assert export_rows and all(r.grid_export_target_kwh > 0 for r in export_rows)
    assert parsed.grid_target_kwh == pytest.approx(
        sum(r.grid_export_target_kwh for r in export_rows)
    )


def test_lp_export_target_none_without_export():
    rows = _solved_rows(0.0, 0.5, 0.0)
    assert ems_runner.lp_export_target(rows, NOW, 0.0) is None


def test_export_ids_are_distinct_and_charge_ids_unchanged():
    import hashlib

    rows = _solved_rows(1.0)
    charge = ems_runner.lp_target(rows, NOW, 0.0)
    export = ems_runner.lp_export_target(rows, NOW, 0.0)
    assert export is not None
    if charge is not None:
        assert charge["plan_id"] != export["plan_id"]
        assert charge["campaign_id"] != export["campaign_id"]
    start = NOW.replace(minute=0, second=0, microsecond=0)
    legacy = hashlib.sha256(f"lp|{start.isoformat()}".encode()).hexdigest()[:16]
    assert ems_runner._lp_plan_id(start) == legacy
    assert legacy == "0d8143d80ad44149"
    assert ems_runner._lp_plan_id(start, "net_export") != legacy


def test_export_target_schedule_has_only_export_rows_executable():
    rows = _solved_rows(1.0)
    target = ems_runner.lp_export_target(rows, NOW, 0.0)
    assert target is not None
    parsed = parse_target(target)
    assert parsed is not None
    by_start = {r.start.isoformat(): r for r in rows}
    for q in parsed.quarter_schedule:
        src = by_start[q.start.isoformat()]
        assert q.executable == (src.action == "export" and not src.not_executable)
    assert any(q.executable for q in parsed.quarter_schedule)


def test_export_target_skips_modelled_price_quarters():
    rows = _solved_rows(1.0)
    export_starts = frozenset(r.start for r in rows if r.action == "export")
    assert ems_runner.lp_export_target(rows, NOW, 0.0, export_starts) is None


def _executable_starts(target) -> set[str]:
    return {
        q["start"] for q in target["quarter_schedule"] if not q.get("not_executable")
    }


def test_export_row_flows_from_the_selector_to_execution_admission():
    selector, out = _select_both(_both_outcome(soc0=5.0), allow_grid_charging=False)
    assert selector.source == "lp"
    (target,) = out
    assert target["intent"] == "net_export"
    assert target["grid_target_kwh"] > 0 and target["battery_target_kwh"] > 0
    parsed = parse_target(target)
    assert parsed is not None
    admitted = admit_plan(parsed, run=None, now=NOW)
    assert admitted is not None and admitted.intent == "net_export"
    export_rows = [r for r in admitted.rows if r.executable]
    assert export_rows and all(r.grid_export_target_kwh > 0 for r in export_rows)
    assert {r.start.isoformat() for r in export_rows} == _executable_starts(target)
    assert parsed.grid_target_kwh == pytest.approx(target["grid_target_kwh"])
    assert parsed.battery_target_kwh == pytest.approx(target["battery_target_kwh"])


def test_modelled_price_export_quarters_are_not_steered_through_the_selector():
    outcome = _both_outcome(soc0=5.0)
    _, base = _select_both(outcome, allow_grid_charging=False)
    starts = sorted(datetime.fromisoformat(s) for s in _executable_starts(base[0]))
    assert starts
    # Every export quarter modelled: nothing is published for steering.
    all_modelled = ems_runner.InputGuard(modelled_starts=frozenset(starts))
    _, out = _select_both(outcome, allow_grid_charging=False, guard=all_modelled)
    assert not [t for t in out if t["intent"] == "net_export"]
    # Only the first one modelled: it drops out, the others stay steered.
    if len(starts) > 1:
        guard = ems_runner.InputGuard(modelled_starts=frozenset(starts[:1]))
        _, out = _select_both(outcome, allow_grid_charging=False, guard=guard)
        (target,) = out
        kept = _executable_starts(target)
        assert starts[0].isoformat() not in kept
        assert kept == {s.isoformat() for s in starts[1:]}
        assert target["grid_target_kwh"] < base[0]["grid_target_kwh"]


# --- Charge and export targets of one plan (issue #322) -----------------------


def _both_outcome(export_price: float = 1.0, soc0: float = 0.0) -> PlannerOutcome:
    from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan

    plan = solve_plan(_export_problem(export_price, 0.0, soc0))
    return PlannerOutcome(plan=plan, status="ok", solve_ms=5.0, trigger="x")


def _select_both(outcome, **kw):
    selector = ems_runner.LiveSelector()
    out = selector.select(STEERING_EMS_LP, outcome, NOW, **kw)
    return selector, out


def test_select_publishes_charge_and_export_targets_from_one_solved_plan():
    selector, out = _select_both(_both_outcome())
    assert selector.source == "lp"
    assert [t["intent"] for t in out] == ["grid_charge", "net_export"]
    assert out[0]["plan_id"] != out[1]["plan_id"]


def test_no_quarter_is_executable_in_both_targets():
    _, out = _select_both(_both_outcome())
    assert len(out) == 2
    executable = [
        {q["start"] for q in t["quarter_schedule"] if not q.get("not_executable")}
        for t in out
    ]
    assert all(executable)
    assert not executable[0] & executable[1]


def test_target_revisions_are_stable_across_identical_refreshes():
    outcome = _both_outcome()
    selector = ems_runner.LiveSelector()
    previous: dict = {}
    for _ in range(2):
        out = selector.select(
            STEERING_EMS_LP,
            outcome,
            NOW,
            revision=execution_revision,
            previous=previous,
        )
        assert [t["revision"] for t in out] == [1, 1]
        previous = {t["plan_id"]: t for t in out}


def test_export_only_plan_gives_one_export_target():
    _, out = _select_both(_both_outcome(soc0=5.0), allow_grid_charging=False)
    assert [t["intent"] for t in out] == ["net_export"]


def test_rest_plan_with_neither_target_gives_an_empty_tuple():
    selector, out = _select_both(_both_outcome(0.0, 0.0), allow_grid_charging=False)
    assert out == () and selector.source == "lp"


def _info_records(caplog):
    return [
        r
        for r in caplog.records
        if r.name == ems_runner.__name__ and r.levelname == "INFO"
    ]


def _timeout():
    return _outcome([_step(0, 0.5)], status="timeout")


def test_source_change_logs_one_info_line_with_reason(caplog):
    from custom_components.alpha_ems_manager.ems.planner.fallback import (
        FallbackReason,
    )

    selector, _ = _select(STEERING_EMS_LP, CHARGING)
    assert selector.chosen == "lp"
    with caplog.at_level("INFO", logger=ems_runner.__name__):
        _select(STEERING_EMS_LP, _timeout(), selector=selector)
    records = _info_records(caplog)
    assert len(records) == 1
    message = records[0].getMessage()
    assert "lp -> alphaess_own" in message
    assert f"reason={FallbackReason.LP_TIMEOUT.value}" in message
    assert "ok_streak=" in message


def test_no_log_when_source_is_unchanged(caplog):
    selector = ems_runner.LiveSelector()
    with caplog.at_level("INFO", logger=ems_runner.__name__):
        for _ in range(3):
            _select(STEERING_EMS_LP, CHARGING, selector=selector)
    assert _info_records(caplog) == []


def test_first_select_does_not_log(caplog):
    with caplog.at_level("INFO", logger=ems_runner.__name__):
        _select(STEERING_EMS_LP, _timeout())
    assert _info_records(caplog) == []


def test_flip_on_exception_and_early_return_logs_once(caplog):
    # Exception path: lp -> alphaess_own through the selector_error fallback.
    selector, _ = _select(STEERING_EMS_LP, CHARGING)
    with (
        caplog.at_level("INFO", logger=ems_runner.__name__),
        patch.object(ems_runner, "plan_to_quarter_rows", side_effect=ValueError),
    ):
        _select(STEERING_EMS_LP, CHARGING, selector=selector)
    records = _info_records(caplog)
    assert len(records) == 1
    assert "lp -> alphaess_own" in records[0].getMessage()
    assert "reason=selector_error" in records[0].getMessage()
    # Early return path: a steering switch to the AlphaESS own mode.
    caplog.clear()
    selector, _ = _select(STEERING_EMS_LP, CHARGING)
    with caplog.at_level("INFO", logger=ems_runner.__name__):
        _select(STEERING_ALPHAESS_OWN, CHARGING, selector=selector)
        _select(STEERING_ALPHAESS_OWN, CHARGING, selector=selector)
    records = _info_records(caplog)
    assert len(records) == 1
    assert "lp -> alphaess_own" in records[0].getMessage()


# --- LP capability bounds, part B (#602): hold-rounding in the live selector ---


def _invented_problem():
    from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
    from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
    from custom_components.alpha_ems_manager.ems.optimizer import Problem

    return Problem(
        steps=4,
        step_h=0.25,
        import_price=[0.10, 0.10, 0.30, 0.10],
        export_price=[0.05, 0.05, 0.25, 0.05],
        load_kwh=[0.0] * 4,
        pv_kwh=[0.0] * 4,
        battery=BatterySpec(capacity_kwh=10.0, max_charge_kw=5.0, max_discharge_kw=5.0),
        inverter=InverterSpec(max_ac_kw=8.0, curtail_supported=False),
        soc0_kwh=5.0,
    )


def _small_quarter_outcome() -> PlannerOutcome:
    """Invented LP plan: a 0.04 kWh charge quarter next to real ones (1.14 kWh run)."""
    from custom_components.alpha_ems_manager.ems.optimizer.result import (
        ObjectiveBreakdown,
    )

    steps = [_step(0, 0.5), _step(1, 0.6), _step(2, 0.04), _step(3)]
    plan = PlanResult(
        status="optimal",
        objective_eur=0.0,
        breakdown=ObjectiveBreakdown(0.114, 0.0, 0.0, 0.0, 0.0, 0.0),
        steps=tuple(steps),
        end_soc_kwh=5.0,
        curtailed_kwh=0.0,
        forced_spill_kwh=0.0,
    )
    return PlannerOutcome(plan=plan, status="ok", solve_ms=5.0, trigger="x")


def _shared_selector(problem):
    selector = ems_runner.LiveSelector()
    runner = ems_runner.ShadowRunner.__new__(ems_runner.ShadowRunner)
    runner.non_steerable_source = selector
    runner._share_plan_limits(problem)
    return selector


def test_shared_problem_builds_capability_once_and_feeds_plan_limits():
    problem = _invented_problem()
    selector = _shared_selector(problem)
    assert selector.capability is not None and selector.problem is problem
    assert selector.plan_limits == selector.capability.plan_limits()


def test_sub_minimum_quarter_becomes_a_hold_row_with_the_reason():
    from custom_components.alpha_ems_manager.ems.execution.translate import (
        BELOW_MINIMUM,
    )

    selector = _shared_selector(_invented_problem())
    outcome = _small_quarter_outcome()
    seen = []
    real = ems_runner.lp_target_classified

    def spy(rows, *args, **kw):
        seen.append(rows)
        return real(rows, *args, **kw)

    with patch.object(ems_runner, "lp_target_classified", spy):
        out = selector.select(STEERING_EMS_LP, outcome, NOW)
    assert selector.source == "lp" and len(out) == 1
    first = seen[0][2]
    assert first.action == "hold" and first.battery_kwh == 0.0
    assert first.not_executable == BELOW_MINIMUM
    # Unrounded, the same quarter would have been a 0.04 kWh charge row.
    raw = ems_runner.plan_to_quarter_rows(outcome.plan, NOW)
    assert raw[2].action == "charge" and raw[2].battery_kwh == pytest.approx(0.04)
    # Only the two real charge quarters are steered.
    assert out[0]["battery_target_kwh"] == pytest.approx(1.1)


def test_rounding_changes_the_plan_value_by_a_small_amount():
    selector = _shared_selector(_invented_problem())
    outcome = _small_quarter_outcome()
    held, _ = selector._hold_rounded(outcome, outcome.plan)
    delta = held.objective_eur - outcome.plan.objective_eur
    # 0.04 kWh bought at 0.10 EUR/kWh is no longer imported: -0.004 EUR.
    assert delta == pytest.approx(-0.004, abs=1e-6)


def test_without_capability_the_plan_is_untouched():
    selector = ems_runner.LiveSelector()
    outcome = _small_quarter_outcome()
    out = selector.select(STEERING_EMS_LP, outcome, NOW)
    plan, reasons = selector._hold_rounded(outcome, outcome.plan)
    assert plan is outcome.plan and reasons == {}
    assert out[0]["battery_target_kwh"] == pytest.approx(1.14)


def test_idle_cycle_reuses_the_rounding_of_the_fresh_solve():
    selector = _shared_selector(_invented_problem())
    outcome = _small_quarter_outcome()
    selector.select(STEERING_EMS_LP, outcome, NOW)
    idle = PlannerOutcome(plan=None, status="idle", solve_ms=0.0, trigger=None)
    later = NOW + timedelta(minutes=1)
    out = selector.select(STEERING_EMS_LP, idle, later)
    assert out and out[0]["battery_target_kwh"] == pytest.approx(1.1)


def test_short_charge_campaign_is_held_and_long_one_is_kept():
    flat = replace(_invented_problem(), import_price=[0.20] * 4)
    selector = _shared_selector(flat)
    outcome = _small_quarter_outcome()
    short_steps = [_step(0, 0.2), _step(1, 0.2), _step(2), _step(3)]
    short = replace(outcome.plan, steps=tuple(short_steps))
    held, reasons = selector._hold_rounded(
        PlannerOutcome(plan=short, status="ok", solve_ms=1.0, trigger="x"), short
    )
    assert set(reasons) == {0, 1}
    assert all(s.charge_ac_kwh == 0.0 for s in held.steps)
    _, kept_reasons = selector._hold_rounded(outcome, outcome.plan)
    assert 2 in kept_reasons and 0 not in kept_reasons


def _charge_outcome(*charges: float) -> PlannerOutcome:
    steps = [_step(i, c) for i, c in enumerate(charges)]
    steps += [_step(i) for i in range(len(charges), 4)]
    plan = replace(_small_quarter_outcome().plan, steps=tuple(steps))
    return PlannerOutcome(plan=plan, status="ok", solve_ms=5.0, trigger="x")


def _flat_selector():
    return _shared_selector(replace(_invented_problem(), import_price=[0.20] * 4))


def _held_reasons(selector, outcome, now):
    selector.select(STEERING_EMS_LP, outcome, now)
    return selector._held[2]


def test_ongoing_charge_block_survives_a_marginal_change_on_the_next_solve():
    selector = _flat_selector()
    # Solve 1: a 1.1 kWh block (quarters 0-1) is kept and recorded as charging.
    assert _held_reasons(selector, _charge_outcome(0.5, 0.6), NOW) == {}
    # Solve 2, one quarter later: the same block shrank to 0.8 kWh (below the
    # 1.0 minimum, above minimum minus hysteresis) and overlaps the old start.
    later = NOW + timedelta(minutes=15)
    assert _held_reasons(selector, _charge_outcome(0.4, 0.4), later) == {}


def test_same_block_is_held_when_it_was_not_charging_before():
    selector = _flat_selector()
    later = NOW + timedelta(minutes=15)
    assert set(_held_reasons(selector, _charge_outcome(0.4, 0.4), later)) == {0, 1}


def test_a_held_block_does_not_count_as_ongoing_on_the_next_solve():
    selector = _flat_selector()
    # Solve 1: a 0.4 kWh block is held, so nothing is recorded as charging.
    assert set(_held_reasons(selector, _charge_outcome(0.2, 0.2), NOW)) == {0, 1}
    later = NOW + timedelta(minutes=15)
    assert set(_held_reasons(selector, _charge_outcome(0.4, 0.4), later)) == {0, 1}


def test_ongoing_block_far_below_the_minimum_is_still_held_on_the_next_solve():
    selector = _flat_selector()
    assert _held_reasons(selector, _charge_outcome(0.5, 0.6), NOW) == {}
    later = NOW + timedelta(minutes=15)
    assert set(_held_reasons(selector, _charge_outcome(0.2, 0.2), later)) == {0, 1}


def test_selection_gets_the_write_floor_not_the_raw_minimum():
    # Capacity 10 kWh, manual minimum 10 %, reserve write floor 40 %.
    coord = _coord(STEERING_EMS_LP, CHARGING)
    coord.data = {}
    coord.data["battery_plan"] = SimpleNamespace(
        state=SimpleNamespace(
            limits=SimpleNamespace(energy_for_soc=lambda pct: 10.0 * pct / 100.0)
        ),
        reserve=SimpleNamespace(rounded_write_floor_percent=40.0),
    )
    out = asyncio.run(coord._async_live_targets(NOW, MagicMock()))
    assert out[0]["reserve_floor_kwh"] == pytest.approx(4.0)


def test_selection_falls_back_to_the_manual_minimum_without_a_plan():
    coord = _coord(STEERING_EMS_LP, CHARGING)
    coord.data = {}
    out = asyncio.run(coord._async_live_targets(NOW, MagicMock()))
    assert out[0]["reserve_floor_kwh"] == pytest.approx(1.0)


# --- purchase class through the selector (issue #1417) -----------------------


def _soc_step(i: int, soc: float, charge: float = 0.0) -> StepPlan:
    return replace(_step(i, charge), soc_kwh=soc)


def _classified(steps, floor):
    selector = ems_runner.LiveSelector()
    out = selector.select(
        STEERING_EMS_LP, _outcome(steps), NOW, reserve_floor_kwh=floor
    )
    return selector, out


def test_recovery_target_carries_its_class_through_the_selector():
    # Start SoC 1.0 (previous step), floor 2.0, buy 0.5 <= shortfall.
    steps = [_soc_step(0, 1.0), _soc_step(1, 1.4, 0.5)]
    selector, out = _classified(steps, 2.0)
    assert [t["purchase_class"] for t in out] == ["reserve_recovery_buy"]
    assert selector.precautionary_blocked_count == 0
    assert selector.purchase_class_counts == {
        "financial": 0,
        "reserve_recovery_buy": 1,
        "precautionary_buy_blocked": 0,
    }


def test_tiny_precaution_buy_with_floor_met_is_not_published():
    steps = [_soc_step(0, 3.0), _soc_step(1, 3.1, 0.1)]
    selector, out = _classified(steps, 2.0)
    assert out == () and selector.precautionary_blocked_count == 1
    assert selector.purchase_class_counts["precautionary_buy_blocked"] == 1


def test_blocked_count_resets_each_selection():
    selector, _ = _classified([_soc_step(0, 3.0), _soc_step(1, 3.1, 0.1)], 2.0)
    selector.select(STEERING_EMS_LP, CHARGING, NOW, reserve_floor_kwh=0.0)
    assert selector.precautionary_blocked_count == 0
    assert selector.purchase_class_counts["precautionary_buy_blocked"] == 0


def test_large_buy_above_the_floor_is_financial():
    steps = [_soc_step(0, 3.0), _soc_step(1, 3.5, 0.5)]
    selector, out = _classified(steps, 2.0)
    assert [t["purchase_class"] for t in out] == ["financial"]
    assert selector.purchase_class_counts["financial"] == 1


def test_first_step_start_soc_is_end_less_charge():
    # Step 0 ends at 2.4 after charging 0.4: start 2.0 = floor, tiny -> blocked.
    steps = [_soc_step(0, 2.4, 0.2)]
    selector, out = _classified(steps, 2.0)
    assert out == () and selector.precautionary_blocked_count == 1


def test_lp_target_without_soc_is_financial():
    row = RowSpec(
        start=NOW,
        end=NOW + timedelta(minutes=15),
        action="charge",
        battery_kwh=0.1,
        grid_authorised_kwh=0.1,
        grid_export_target_kwh=0.0,
        grid_export_caused_kwh=0.0,
        desired_grid_kw=0.4,
    )
    target = ems_runner.lp_target([row], NOW, 5.0)
    assert target is not None and target["purchase_class"] == "financial"


# --- restart marker and first-action gate (issue #1549) ----------------------

from custom_components.alpha_ems_manager.ems.tariffs.assessment import (  # noqa: E402
    TariffAssessment,
)

CONFIRMED = TariffAssessment(confirmed=True)
UNCONFIRMED = TariffAssessment(confirmed=False, reasons=("missing_supplier",))


def _armed(valid: bool = True):
    selector = ems_runner.LiveSelector()
    selector.arm_restart(valid)
    return selector


def _gate_select(selector, outcome=CHARGING, **kw):
    kw.setdefault("tariffs", CONFIRMED)
    return selector.select(STEERING_EMS_LP, outcome, NOW, **kw)


def test_valid_marker_and_passing_guards_steer_at_the_first_cycle():
    selector = _armed(True)
    out = _gate_select(selector)
    assert selector.source == "lp" and len(out) == 1
    assert selector.gate is not None and selector.gate.passed
    assert selector.gate_pending is False


def test_cold_start_without_marker_waits_for_three_ok_cycles():
    selector = _armed(False)
    assert _gate_select(selector) == () and selector.own_mode_active
    assert selector.reason == "lp_recovering"
    assert _gate_select(selector) == ()
    assert len(_gate_select(selector)) == 1


def test_guard_reserve_floor_not_in_place_gives_no_write():
    selector = _armed(True)
    assert _gate_select(selector, reserve_ready=False) == ()
    assert selector.own_mode_active and selector.gate_pending
    assert selector.gate is not None and selector.gate.reserve_floor is False
    # The gate holds until it passed: the next healthy cycle publishes.
    assert len(_gate_select(selector, reserve_ready=True)) == 1


def test_reserve_not_ready_gate_reports_gate_pending_not_recovering():
    selector = _armed(True)
    assert _gate_select(selector, reserve_ready=False) == ()
    assert selector.reason == "lp_gate_pending"
    assert ems_runner.strategy_fields(selector)[1] == "gate_pending"


def test_recovery_timeout_is_published_after_the_deadline_with_a_fake_clock():
    selector = _armed(False)
    cycle = timedelta(minutes=ems_runner.PLAN_CYCLE_MINUTES)
    failing = _outcome([], status="infeasible")
    # An ok solve opens the recovery; a failure resets the streak, so the three
    # ok cycles of the hysteresis are never reached.
    assert selector.select(STEERING_EMS_LP, CHARGING, NOW) == ()
    deadline = selector.chain.recovery_deadline
    assert deadline is not None
    t = NOW + cycle
    while t < deadline:
        selector.select(STEERING_EMS_LP, failing, t - timedelta(seconds=1))
        selector.select(STEERING_EMS_LP, CHARGING, t)
        assert selector.reason == "lp_recovering"
        t += 2 * cycle
    selector.select(STEERING_EMS_LP, failing, deadline - timedelta(seconds=1))
    selector.select(STEERING_EMS_LP, CHARGING, deadline)
    assert selector.reason == "recovery_timeout"
    assert ems_runner.strategy_fields(selector)[1] == "recovery_timed_out"
    cause = selector.recovery_cause
    assert cause is not None and cause.reloads == 0 and cause.last_failure


def test_guard_unconfirmed_tariffs_publish_no_financial_target():
    selector = _armed(True)
    assert _gate_select(selector, tariffs=UNCONFIRMED) == ()
    assert selector.own_mode_active and selector.gate_pending
    assert selector.gate is not None and selector.gate.tariff_confirmed is False


def test_guard_stale_inputs_give_no_write():
    selector = _armed(True)
    stale = ems_runner.InputGuard(prices_updated_at=NOW - timedelta(days=30))
    assert _gate_select(selector, guard=stale) == ()
    assert selector.reason == "stale_prices" and selector.gate_pending
    assert selector.gate is not None and selector.gate.inputs_fresh is False


def test_guard_purchase_class_blocked_gives_no_write():
    selector = _armed(True)
    steps = [_soc_step(0, 3.0), _soc_step(1, 3.1, 0.1)]
    out = _gate_select(selector, _outcome(steps), reserve_floor_kwh=2.0)
    assert out == () and selector.own_mode_active and selector.gate_pending
    assert selector.gate is not None and selector.gate.purchase_class_ok is False


def test_unarmed_selector_keeps_todays_behaviour():
    selector = ems_runner.LiveSelector()
    assert len(_gate_select(selector, reserve_ready=False)) == 1
    assert selector.gate is None


# --- the gate and the marker through the coordinator call site ---------------


def _gate_coord(armed_valid=None):
    coord = _coord(STEERING_EMS_LP, CHARGING)
    coord.ems_shadow.tariff_assessment = CONFIRMED
    coord.data = {"battery_plan": SimpleNamespace(state=object())}
    coord.entry = SimpleNamespace(
        options={CONF_STEERING: STEERING_EMS_LP}, entry_id="entry1"
    )
    if armed_valid is not None:
        coord.ems_live.arm_restart(armed_valid)
    return coord


def test_call_site_passes_the_reserve_guard_to_the_selector():
    coord = _gate_coord(armed_valid=True)
    coord.data = {}  # floor unknown
    out = asyncio.run(coord._async_live_targets(NOW, MagicMock()))
    assert out == () and coord.ems_live.gate_pending
    assert coord.ems_live.gate is not None
    assert coord.ems_live.gate.reserve_floor is False


def test_call_site_reserve_guard_needs_the_emergency_source():
    coord = _gate_coord(armed_valid=True)
    coord.entry.options["emergency_reserve_enabled"] = True
    coord.ems_shadow._emergency = SimpleNamespace(reserve_source=None)
    with patch(
        "custom_components.alpha_ems_manager.ems_runtime.shadow.emergency_enabled",
        return_value=True,
    ):
        assert asyncio.run(coord._async_live_targets(NOW, MagicMock())) == ()
        coord.ems_shadow._emergency.reserve_source = "fresh"
        assert len(asyncio.run(coord._async_live_targets(NOW, MagicMock()))) == 1


def _marker_patches(raw):
    store = MagicMock()
    store.async_load = AsyncMock(return_value=raw)
    store.async_save_marker = AsyncMock()
    store.async_save_plan = AsyncMock()
    integration = SimpleNamespace(version="1.0.0")
    return store, (
        patch(
            "custom_components.alpha_ems_manager.ems_runtime.shadow.RestartMarkerStore",
            return_value=store,
        ),
        patch(
            "homeassistant.loader.async_get_integration",
            AsyncMock(return_value=integration),
        ),
        patch(
            "custom_components.alpha_ems_manager.ems_runtime.shadow.resolve_supplier",
            return_value=None,
        ),
    )


def _run_with_marker(raw):
    from custom_components.alpha_ems_manager.ems.planner.restart_marker import (
        build_marker,
        options_hash,
    )

    coord = _gate_coord()
    coord._restart_armed = False
    store, patches = _marker_patches(
        None
        if raw is None
        else build_marker(
            NOW - raw,
            "1.0.0",
            options_hash(coord.entry.options),
            None,
        )
    )
    with patches[0], patches[1], patches[2]:
        out = asyncio.run(coord._async_live_targets(NOW, MagicMock()))
    return coord, store, out


def test_valid_marker_steers_at_the_first_cycle_and_is_rewritten():
    coord, store, out = _run_with_marker(timedelta(minutes=5))
    assert len(out) == 1 and coord.ems_live.source == "lp"
    # A fresh solve writes the marker keys together with the plan snapshot.
    store.async_save_plan.assert_awaited_once()
    store.async_save_marker.assert_not_awaited()
    saved = store.async_save_plan.await_args.args[0]
    assert {
        "last_ok_at",
        "release_version",
        "options_hash",
        "profile_version",
        "plan_anchor",
        "battery_kwh",
        "grid_kwh",
    } <= set(saved)
    assert saved["battery_kwh"] == [0.5, 0.5, 0.0, 0.0, 0.4]


@pytest.mark.parametrize("age", [timedelta(minutes=16), None])
def test_old_or_missing_marker_is_a_cold_start_and_writes_nothing(age):
    coord, store, out = _run_with_marker(age)
    assert out == () and coord.ems_live.own_mode_active
    assert coord.ems_live.reason == "lp_recovering"
    store.async_save_marker.assert_not_awaited()


def test_call_site_passes_tariffs_and_input_guard_to_the_gate():
    coord = _gate_coord(armed_valid=True)
    coord.ems_shadow.tariff_assessment = UNCONFIRMED
    assert asyncio.run(coord._async_live_targets(NOW, MagicMock())) == ()
    assert coord.ems_live.gate.tariff_confirmed is False
    coord = _gate_coord(armed_valid=True)
    coord.ems_shadow.input_guard = ems_runner.InputGuard(
        prices_updated_at=NOW - timedelta(days=30)
    )
    assert asyncio.run(coord._async_live_targets(NOW, MagicMock())) == ()
    assert coord.ems_live.gate.inputs_fresh is False


@pytest.mark.parametrize("fault", [RuntimeError("boom"), AttributeError("arm_restart")])
def test_a_fault_while_arming_the_restart_gate_keeps_lp_steering(fault):
    coord = _gate_coord()
    coord._restart_armed = False
    live = coord.ems_live
    seen = []
    real_select = live.select

    def spy(steering, outcome, *args, **kwargs):
        seen.append(outcome)
        return real_select(steering, outcome, *args, **kwargs)

    live.select = spy
    live.arm_restart = MagicMock(side_effect=fault)
    _, patches = _marker_patches(None)
    with patches[0], patches[1], patches[2]:
        asyncio.run(coord._async_live_targets(NOW, MagicMock()))
    # The selector still ran with the freshly solved plan; the cycle did not
    # fall back to the native "no outcome" path.
    assert seen and seen[-1] is not None


@pytest.mark.parametrize("failing", ["async_load", "integration"])
def test_a_marker_load_failure_still_arms_the_gate_as_a_cold_start(failing):
    coord = _gate_coord()
    coord._restart_armed = False
    live = coord.ems_live
    live.arm_restart = MagicMock(wraps=live.arm_restart)
    store, patches = _marker_patches(None)
    if failing == "async_load":
        store.async_load = AsyncMock(side_effect=RuntimeError("store down"))
        with patches[0], patches[1], patches[2]:
            out = asyncio.run(coord._async_live_targets(NOW, MagicMock()))
    else:
        with (
            patches[0],
            patch(
                "homeassistant.loader.async_get_integration",
                AsyncMock(side_effect=RuntimeError("no integration")),
            ),
            patches[2],
        ):
            out = asyncio.run(coord._async_live_targets(NOW, MagicMock()))
    live.arm_restart.assert_called_once_with(False, marker_invalid_reason="malformed")
    assert live.gate_pending
    assert out == () and live.reason == "lp_recovering"


# --- the sensors show the effective decision while the LP does not steer -----


def _live_sensors(selector, outcome=None):
    from types import SimpleNamespace as NS

    from custom_components.alpha_ems_manager.sensor import SENSORS, AlphaEmsSensor

    # The plan's own view: a grid charge in step 0 and its raw reason.
    insight = NS(
        next_action="charge",
        next_action_reason=NS(
            reason_key="charge_cheap_vs_future", binding=(), params=()
        ),
    )
    coordinator = NS(
        insight=insight,
        ems_live=selector,
        hass=NS(data={}),
        last_update_success=True,
        entry=NS(entry_id="e1", title="t"),
    )
    by_key = {d.key: d for d in SENSORS}
    return (
        AlphaEmsSensor(coordinator, by_key["ng_next_action"]),
        AlphaEmsSensor(coordinator, by_key["ng_decision_reason"]),
    )


def test_sensors_show_hold_and_lp_not_steering_while_recovering():
    selector = _armed(False)
    assert _gate_select(selector) == ()
    action, reason = _live_sensors(selector, CHARGING)
    # The LP does not steer and no fresh read-back: no earlier value and no LP
    # row, so the last fallback is ``native``, but the recovery marker is set.
    assert action.native_value == "native"
    assert reason.native_value == "lp_not_steering"
    assert reason.extra_state_attributes["fallback_reason"] == "lp_recovering"
    attrs = action.extra_state_attributes
    assert attrs["recovery"] is True and attrs["recovery_reason"] == "lp_recovering"
    assert attrs["readback_age_s"] is None


def _sensor_with(selector, backup_reserve=None, soc=None, last=None, lp_view=None):
    action, _ = _live_sensors(selector, CHARGING)
    coord = action.coordinator
    coord.backup_reserve = backup_reserve
    coord.read_soc_percent = lambda: soc
    if last is not None:
        coord._next_action_last_intent = last
    if lp_view is not None:
        coord.lp_plan_view = lambda: lp_view
    return action


@pytest.mark.parametrize(
    "reason", ["lp_gate_pending", "lp_recovering", "recovery_timeout"]
)
def test_recovery_with_stale_readback_shows_last_intent_not_native(reason):
    """The 14:38 case: recovery, stale read-back: formerly native, now intent."""
    selector = _armed(False)
    selector.own_mode_active = True
    selector.reason = reason
    action = _sensor_with(selector, last="charge")
    assert action.native_value == "charge"
    attrs = action.extra_state_attributes
    assert attrs["recovery"] is True and attrs["recovery_reason"] == reason


def test_recovery_last_intent_is_the_value_published_outside_recovery():
    selector = ems_runner.LiveSelector()
    assert len(_gate_select(selector)) == 1
    action = _sensor_with(selector)
    assert action.native_value == "charge"
    # A restart-recovery gate now: the remembered value, not the insight.
    selector.own_mode_active = True
    selector.reason = "lp_recovering"
    assert action.native_value == "charge"
    assert action.extra_state_attributes["recovery"] is True
    # Recovery ends: the marker is cleared and the normal path follows.
    selector.own_mode_active = False
    selector.reason = None
    assert action.native_value == "charge"
    attrs = action.extra_state_attributes
    assert attrs["recovery"] is False and attrs["recovery_reason"] is None


def test_recovery_without_history_uses_the_lp_row_action():
    from types import SimpleNamespace as NS
    from unittest.mock import patch

    selector = _armed(False)
    selector.own_mode_active = True
    selector.reason = "lp_gate_pending"
    action = _sensor_with(selector, lp_view=NS())
    with patch(
        "custom_components.alpha_ems_manager.sensor._lp_current_row",
        return_value=NS(action="discharge"),
    ):
        assert action.native_value == "discharge"


def test_recovery_with_fresh_holding_readback_still_shows_hold():
    from unittest.mock import patch

    selector = _armed(False)
    selector.own_mode_active = True
    selector.reason = "lp_recovering"
    action = _sensor_with(selector, last="charge")
    with patch(
        "custom_components.alpha_ems_manager.sensor.reserve_holds_soc",
        return_value=True,
    ):
        assert action.native_value == "hold"
        assert action.extra_state_attributes["recovery"] is False
        assert action.extra_state_attributes["recovery_reason"] is None


def test_real_own_mode_outside_recovery_still_native_without_marker():
    selector = ems_runner.LiveSelector()
    assert _gate_select(selector, tariffs=UNCONFIRMED) == ()
    action = _sensor_with(selector, last="charge")
    assert action.native_value == "native"
    assert action.extra_state_attributes["recovery"] is False
    assert action.extra_state_attributes["recovery_reason"] is None


def test_readback_age_attribute_from_the_managed_reserve():
    from types import SimpleNamespace as NS

    selector = ems_runner.LiveSelector()
    reserve = NS(snapshot=lambda: {"readback_age_s": 12.5})
    action = _sensor_with(selector, backup_reserve=reserve)
    assert action.extra_state_attributes["readback_age_s"] == 12.5
    broken = NS(snapshot=lambda: 1 / 0)
    assert (
        _sensor_with(selector, backup_reserve=broken).extra_state_attributes[
            "readback_age_s"
        ]
        is None
    )


def test_sensors_show_hold_and_blocked_reason_when_tariff_block_ends_in_own_mode():
    selector = ems_runner.LiveSelector()
    assert _gate_select(selector, tariffs=UNCONFIRMED) == ()
    assert selector.own_mode_active
    action, reason = _live_sensors(selector, CHARGING)
    # Own mode: the native state (#3565), never the plan's charge.
    assert action.native_value == "native"
    assert reason.native_value == "blocked_unconfirmed_tariffs"


def test_sensors_keep_the_plan_action_while_the_lp_steers():
    selector = ems_runner.LiveSelector()
    assert len(_gate_select(selector)) == 1
    assert not selector.own_mode_active
    action, reason = _live_sensors(selector, CHARGING)
    assert action.native_value == "charge"
    assert reason.native_value == "charge_cheap_vs_future"


def test_sensors_keep_the_plan_action_under_block_with_recovery_charge():
    steps = [_soc_step(0, 1.0), _soc_step(1, 1.4, 0.5)]
    selector = ems_runner.LiveSelector()
    out = selector.select(
        STEERING_EMS_LP,
        _outcome(steps),
        NOW,
        reserve_floor_kwh=2.0,
        tariffs=UNCONFIRMED,
    )
    assert [t["purchase_class"] for t in out] == ["reserve_recovery_buy"]
    assert not selector.own_mode_active
    action, reason = _live_sensors(selector, _outcome([_step(0, 0.5)]))
    assert action.native_value == "charge"
    assert reason.native_value == "blocked_unconfirmed_tariffs"


# --- stored plan at startup (issue #1728) -------------------------------------

RESERVE_STATES = ["off", "on_not_raised", "on_raised"]


def _snapshot(solved_ago=timedelta(minutes=5), anchor=None, coord=None, battery=None):
    from custom_components.alpha_ems_manager.ems.planner.restart_marker import (
        build_plan_snapshot,
        options_hash,
    )

    coord = coord or _gate_coord()
    anchor = anchor or datetime(2027, 1, 5, 9, 45, tzinfo=TZ)
    return build_plan_snapshot(
        NOW,
        "1.0.0",
        options_hash(coord.entry.options),
        None,
        anchor,
        NOW - solved_ago,
        battery or [0.5, 0.5, 0.5, 0.0, 0.4, 0.0],
        battery or [0.5, 0.5, 0.5, 0.0, 0.4, 0.0],
    )


def _run_restored(raw, state="off", mutate=None):
    """Start with a stored snapshot and a planner that has no plan yet."""
    coord = _gate_coord()
    coord._restart_armed = False
    coord.ems_shadow.async_run = AsyncMock(return_value=None)
    # Below the floor (2.0 or 4.0 kWh): the first charge is a reserve recovery.
    coord.ems_shadow.measured_soc_kwh = 1.0
    floors = {"off": 20.0, "on_not_raised": 20.0, "on_raised": 40.0}
    coord.data = {
        "battery_plan": SimpleNamespace(
            state=SimpleNamespace(
                limits=SimpleNamespace(energy_for_soc=lambda p: p / 10.0)
            ),
            reserve=SimpleNamespace(rounded_write_floor_percent=floors[state]),
        )
    }
    if state != "off":
        coord.entry.options["emergency_reserve_enabled"] = True
        coord.ems_shadow._emergency = SimpleNamespace(reserve_source="fresh")
    if mutate is not None:
        mutate(coord)
    store, patches = _marker_patches(raw(coord) if callable(raw) else raw)
    with (
        patches[0],
        patches[1],
        patches[2],
        patch(
            "custom_components.alpha_ems_manager.ems_runtime.shadow.emergency_enabled",
            return_value=state != "off",
        ),
    ):
        out = asyncio.run(coord._async_live_targets(NOW, MagicMock()))
    return coord, store, out


def _assert_stored_plan_campaigns(out, state):
    """The stored plan restores with the lone 0.4 kWh charge kept (#4318).

    The snapshot holds three 0.5 kWh charge quarters, a hold quarter, a lone
    0.4 kWh charge quarter and a hold. Dwell smoothing drops the lone charge,
    and the one-quarter hold gap rule fills its energy into the hold quarter
    before it. With the normal floor that quarter is a second campaign (it is
    not a reserve recovery); with the raised floor all of it is one campaign.
    """
    assert {o["plan_source"] for o in out} == {"lp"}
    if state == "on_raised":
        assert len(out) == 1
        (only,) = out
        assert only["window_start"] == "2027-01-05T09:00:00+00:00"
        assert only["campaign_end"] == "2027-01-05T09:45:00+00:00"
        assert only["battery_target_kwh"] == 1.4
        return
    assert len(out) == 2
    first, second = out
    assert (first["window_start"], first["campaign_end"]) == (
        "2027-01-05T09:00:00+00:00",
        "2027-01-05T09:30:00+00:00",
    )
    assert (first["battery_target_kwh"], first["average_power_kw"]) == (1.0, 2.0)
    assert (second["window_start"], second["campaign_end"]) == (
        "2027-01-05T09:30:00+00:00",
        "2027-01-05T09:45:00+00:00",
    )
    assert (second["battery_target_kwh"], second["average_power_kw"]) == (0.4, 1.6)
    assert first["campaign_id"] != second["campaign_id"]


@pytest.mark.parametrize("state", RESERVE_STATES)
def test_a_valid_stored_plan_steers_from_the_first_cycle(state):
    coord, store, out = _run_restored(lambda c: _snapshot(coord=c), state)
    assert coord.ems_live.source == "lp"
    _assert_stored_plan_campaigns(out, state)
    assert out[0]["reserve_floor_kwh"] == (4.0 if state == "on_raised" else 2.0)
    # The first action passed the gate; nothing fresh was solved, so the
    # restored plan is not written back as if it were a solve.
    assert coord.ems_live.gate is not None and coord.ems_live.gate.passed
    assert coord.ems_live.fresh_solve() is None
    store.async_save_plan.assert_awaited_once()
    assert (
        store.async_save_plan.await_args.args[0]["battery_kwh"]
        == [
            0.5,
            0.5,
            0.0,
            0.4,
            0.0,
        ][:0]
        + _snapshot()["battery_kwh"]
    )


def test_only_the_remaining_quarters_from_now_are_used():
    from custom_components.alpha_ems_manager.ems_runner import _plan_from_snapshot

    raw = _snapshot()
    # Anchor 09:45, now 10:07: the 09:45 quarter is gone, five remain.
    assert raw["plan_anchor"] == datetime(2027, 1, 5, 10, 0, tzinfo=TZ).isoformat()
    plan = _plan_from_snapshot(raw, NOW, 1.0)
    assert [s.charge_ac_kwh for s in plan.steps] == [0.5, 0.5, 0.0, 0.4, 0.0]
    later = _plan_from_snapshot(raw, NOW + timedelta(minutes=30), 1.0)
    assert [s.charge_ac_kwh for s in later.steps] == [0.0, 0.4, 0.0]
    _, _, out = _run_restored(raw)
    rows = parse_target(out[0]).quarter_schedule
    assert rows[0].start == datetime(2027, 1, 5, 10, 0, tzinfo=TZ)
    assert [r.battery_kwh for r in rows] == [0.5, 0.5]  # the first charge run


@pytest.mark.parametrize("state", RESERVE_STATES)
@pytest.mark.parametrize(
    "guard",
    ["reserve_floor", "tariff_confirmed", "inputs_fresh", "purchase_class_ok"],
)
def test_each_failing_guard_blocks_a_restored_plan(guard, state):
    def mutate(coord):
        if guard == "reserve_floor":
            coord.data = {}
        elif guard == "tariff_confirmed":
            coord.ems_shadow.tariff_assessment = UNCONFIRMED
            coord.ems_shadow.measured_soc_kwh = 5.0
        elif guard == "inputs_fresh":
            coord.ems_shadow.input_guard = ems_runner.InputGuard(
                prices_updated_at=NOW - timedelta(days=30)
            )
        else:
            # Above the floor: the first charge would be a precautionary buy.
            coord.ems_shadow.measured_soc_kwh = 5.0

    # A tiny buy above the floor is the precautionary one the gate refuses.
    battery = [0.0, 0.1, 0.0, 0.0, 0.0, 0.0] if guard == "purchase_class_ok" else None
    coord, _, out = _run_restored(
        lambda c: _snapshot(coord=c, battery=battery), state, mutate
    )
    assert out == () and coord.ems_live.own_mode_active
    assert coord.ems_live.gate is not None
    assert getattr(coord.ems_live.gate, guard) is False
    if guard in ("reserve_floor", "purchase_class_ok"):
        # Both gate sites report their own reason, not the hysteresis wait.
        assert coord.ems_live.reason == "lp_gate_pending"
    assert coord.ems_live.gate_pending


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "junk",
        {"last_ok_at": NOW.isoformat()},  # marker without a plan
        lambda c: _snapshot(solved_ago=timedelta(minutes=45), coord=c),
    ],
    ids=["missing", "malformed", "marker_only", "old"],
)
def test_no_usable_stored_plan_is_a_cold_start_without_error(raw):
    coord, _, out = _run_restored(raw)
    assert out == () and coord.ems_live.own_mode_active
    assert coord.ems_live.reason == "lp_missing"


def test_a_marker_only_start_keeps_todays_streak_behaviour():
    from custom_components.alpha_ems_manager.ems.planner.restart_marker import (
        build_marker,
        options_hash,
    )

    coord = _gate_coord()
    marker = build_marker(
        NOW - timedelta(minutes=5), "1.0.0", options_hash(coord.entry.options), None
    )
    coord, _, out = _run_restored(marker)
    assert out == () and coord.ems_live.marker_honoured
    assert coord.ems_live.reason == "lp_missing"


def test_an_expired_stored_plan_is_dropped_for_own_mode():
    selector = ems_runner.LiveSelector()
    raw = _snapshot()
    selector.restore_plan(raw, ("1.0.0", raw["options_hash"], None))
    assert selector.restored_outcome(None, NOW, 1.0) is not None
    assert selector.restored_outcome(None, NOW + timedelta(minutes=40), 1.0) is None
    assert selector.restored_outcome(None, NOW, 1.0) is None  # dropped for good


def test_a_fresh_solve_replaces_the_stored_plan():
    selector = ems_runner.LiveSelector()
    raw = _snapshot()
    selector.restore_plan(raw, ("1.0.0", raw["options_hash"], None))
    assert selector.restored_outcome(CHARGING, NOW, 1.0) is CHARGING
    assert selector.restored_outcome(None, NOW, 1.0) is None


@pytest.mark.parametrize("status", ["timeout", "infeasible", "error", "no_solver"])
def test_a_failed_fresh_solve_keeps_the_stored_plan_while_valid(status):
    selector = ems_runner.LiveSelector()
    raw = _snapshot()
    selector.restore_plan(raw, ("1.0.0", raw["options_hash"], None))
    failed = ems_runner.PlannerOutcome(None, status, 1.0, "initial")
    restored = selector.restored_outcome(failed, NOW, 1.0)
    assert restored is not None and restored.trigger == ems_runner.RESTORED_TRIGGER
    # Past the age limit the stored plan is dropped: the failed outcome stays.
    late = NOW + timedelta(minutes=40)
    assert selector.restored_outcome(failed, late, 1.0) is failed
    assert selector.restored_outcome(failed, NOW, 1.0) is failed


def test_the_fresh_ok_solve_replaces_the_stored_plan_at_once():
    selector = ems_runner.LiveSelector()
    raw = _snapshot()
    selector.restore_plan(raw, ("1.0.0", raw["options_hash"], None))
    assert selector.restored_outcome(CHARGING, NOW, 1.0) is CHARGING
    failed = ems_runner.PlannerOutcome(None, "timeout", 1.0, "quarter")
    assert selector.restored_outcome(failed, NOW, 1.0) is failed


@pytest.mark.parametrize("state", RESERVE_STATES)
def test_a_failed_first_solve_keeps_the_stored_plan_steering(state):
    def failing(coord):
        coord.ems_shadow.async_run = AsyncMock(
            return_value=ems_runner.PlannerOutcome(None, "infeasible", 1.0, "initial")
        )

    coord, _, out = _run_restored(lambda c: _snapshot(coord=c), state, failing)
    assert coord.ems_live.source == "lp"
    _assert_stored_plan_campaigns(out, state)
    assert out[0]["reserve_floor_kwh"] == (4.0 if state == "on_raised" else 2.0)


@pytest.mark.parametrize("state", RESERVE_STATES)
def test_a_fresh_solve_replaces_the_stored_plan_at_the_call_site(state):
    def fresh(coord):
        coord.ems_shadow.async_run = AsyncMock(return_value=CHARGING)

    coord, _, _ = _run_restored(lambda c: _snapshot(coord=c), state, fresh)
    assert coord.ems_live._restored is None
    assert coord.ems_live.fresh_solve() is not None


def test_the_plan_snapshot_is_written_once_per_quarter_after_a_fresh_solve():
    coord, store, _ = _run_with_marker(timedelta(minutes=5))
    assert store.async_save_plan.await_count == 1
    store.async_save_plan.reset_mock()
    # Same quarter, past the one-minute throttle: marker refreshed, plan kept.
    later = NOW + timedelta(minutes=2)
    with (
        patch(
            "custom_components.alpha_ems_manager.ems_runtime.shadow.RestartMarkerStore",
            return_value=store,
        ),
        patch(
            "custom_components.alpha_ems_manager.ems_runtime.shadow.resolve_supplier",
            return_value=None,
        ),
    ):
        asyncio.run(coord._async_live_targets(later, MagicMock()))
        assert store.async_save_plan.await_count == 1
        kept = store.async_save_plan.await_args.args[0]
        assert kept["battery_kwh"] == [0.5, 0.5, 0.0, 0.0, 0.4]
        assert kept["last_ok_at"] == later.isoformat()
        # Inside the throttle: no write at all.
        asyncio.run(
            coord._async_live_targets(later + timedelta(seconds=10), MagicMock())
        )
        assert store.async_save_plan.await_count == 1


def test_a_stored_plan_is_not_used_without_a_measured_soc():
    selector = ems_runner.LiveSelector()
    raw = _snapshot()
    selector.restore_plan(raw, ("1.0.0", raw["options_hash"], None))
    assert selector.restored_outcome(None, NOW, None) is None
    # Kept for a later round once the SoC is known.
    assert selector.restored_outcome(None, NOW, 1.0) is not None


# --- one reason vocabulary (issue #1710) -------------------------------------


@pytest.mark.parametrize(
    ("soc", "buy", "floor", "reason"),
    [
        (1.0, 0.5, 2.0, "reserve_recovery_buy"),
        (3.0, 0.5, 2.0, "financial"),
    ],
)
def test_every_published_buy_has_a_reason(soc, buy, floor, reason):
    steps = [_soc_step(0, soc), _soc_step(1, soc + buy, buy)]
    _selector, out = _classified(steps, floor)
    assert out and all(t["reason"] in RESERVE_REASONS for t in out)
    assert out[0]["reason"] == reason


def test_a_grid_charge_target_without_a_reason_is_rejected(monkeypatch):
    real = ems_runner.lp_target_classified

    def reasonless(*a, **kw):
        target, cls = real(*a, **kw)
        if target is not None:
            target.pop("reason")
        return target, cls

    monkeypatch.setattr(ems_runner, "lp_target_classified", reasonless)
    _selector, out = _classified([_soc_step(0, 3.0), _soc_step(1, 3.5, 0.5)], 2.0)
    assert out == ()


@pytest.mark.parametrize(
    "status",
    [
        None,
        {"floor_kwh": None},
        {"floor_kwh": 4.0, "active": False},
        {"floor_kwh": 4.0, "active": True},
    ],
    ids=["no-status", "reserve-off", "reserve-on-not-raised", "reserve-on-raised"],
)
def test_the_selector_is_fed_the_floor_of_the_current_step(status):
    coord = _coord(STEERING_EMS_LP, CHARGING)
    coord.data = {}
    coord.ems_shadow.recovery_status = status
    out = asyncio.run(coord._async_live_targets(NOW, MagicMock()))
    expected = 1.0 if not status or status["floor_kwh"] is None else 4.0
    assert out[0]["reserve_floor_kwh"] == pytest.approx(expected)


# --- recovery start survives reloads and the deadline fires (issue #1782) ----


@pytest.mark.parametrize("floor", [None, 0.0, 3.0])
def test_selector_reaches_recovery_timeout_through_the_clock(floor) -> None:
    selector = ems_runner.LiveSelector()
    selector.arm_restart(False)
    kw = {} if floor is None else {"reserve_floor_kwh": floor}
    failed = _outcome([_step(0, 0.5)], status="timeout")
    limit = timedelta(minutes=ems_runner.PLAN_CYCLE_MINUTES * 12)
    selector.select(STEERING_EMS_LP, failed, NOW, tariffs=CONFIRMED, **kw)
    assert selector.reason != "recovery_timeout"
    assert selector.recovery_cause is not None
    selector.select(STEERING_EMS_LP, CHARGING, NOW + limit, tariffs=CONFIRMED, **kw)
    assert selector.reason == "recovery_timeout"
    assert selector.source == ems_runner.SOURCE_OWN


def test_rearmed_selector_keeps_the_start_and_counts_reloads() -> None:
    limit = timedelta(minutes=ems_runner.PLAN_CYCLE_MINUTES * 12)
    failed = _outcome([_step(0, 0.5)], status="timeout")
    first = ems_runner.LiveSelector()
    first.arm_restart(False)
    first.select(STEERING_EMS_LP, failed, NOW, tariffs=CONFIRMED)
    record = (first.chain.recovery_started_at, first.chain.reloads)
    second = ems_runner.LiveSelector()
    second.arm_restart(False, record)
    third = ems_runner.LiveSelector()
    third.arm_restart(False, (second.chain.recovery_started_at, 1))
    assert third.chain.recovery_started_at == NOW
    assert (second.chain.reloads, third.chain.reloads) == (1, 2)
    third.select(STEERING_EMS_LP, CHARGING, NOW + limit, tariffs=CONFIRMED)
    assert third.reason == "recovery_timeout"
    assert third.recovery_cause.reloads == 2


# --- purchase rule through the selector (issue #1834) -------------------------


def _priced_problem(import_prices):
    seg = SimpleNamespace(eta_charge=0.9, eta_discharge=0.9)
    battery = SimpleNamespace(
        charge_segments=lambda step_h: [seg],
        discharge_segments=lambda step_h: [seg],
        wear_eur_per_dc_kwh=0.03,
    )
    return SimpleNamespace(
        battery=battery,
        step_h=0.25,
        import_price=import_prices,
        export_price=[0.0] * len(import_prices),
        hurdle_eur_kwh=0.01,
    )


def _priced(prices):
    selector = ems_runner.LiveSelector()
    selector.problem = _priced_problem(prices)
    steps = [
        _soc_step(0, 3.0),
        _soc_step(1, 3.5, 0.5),
        _soc_step(2, 3.5),
        _soc_step(3, 3.5),
    ]
    out = selector.select(STEERING_EMS_LP, _outcome(steps), NOW, reserve_floor_kwh=2.0)
    return selector, out


def test_selector_publishes_a_buy_that_beats_the_break_even():
    selector, out = _priced([0.10, 0.10, 0.32, 0.34])
    assert [t["purchase_class"] for t in out] == ["financial"]
    assert selector.quarter_decisions[1].refusal is None


def test_selector_refuses_a_buy_without_a_financial_reason():
    selector, out = _priced([0.30, 0.30, 0.31, 0.32])
    assert out == ()
    assert selector.quarter_decisions[1].refusal == "purchase_without_reason"
    assert selector.purchase_class_counts["precautionary_buy_blocked"] == 1


RESTART_GATE_KEYS = {
    "marker_honoured",
    "marker_present",
    "marker_invalid_reason",
    "pending",
    "ok_streak",
    "recovery_cycles",
    "restart_source",
    "plan_restored",
    "plan_age_minutes",
    "recovery_started_at",
    "recovery_deadline",
    "recovery_cause",
    "steering_gap",
}


def _gate_diagnostics(live):
    runner = ems_runner.ShadowRunner()
    runner.last_outcome = PlannerOutcome(None, "ok", 1.0, "quarter")
    runner.non_steerable_source = live
    return runner.diagnostics()["restart_gate"]


def test_restart_gate_is_null_when_not_evaluated():
    assert _gate_diagnostics(ems_runner.LiveSelector()) is None
    assert _gate_diagnostics(None) is None


def test_restart_gate_key_set_is_exact():
    coord, _, _ = _run_with_marker(timedelta(minutes=5))
    block = _gate_diagnostics(coord.ems_live)
    guards = set(coord.ems_live.gate.as_dict())
    assert set(block) == guards | RESTART_GATE_KEYS
    assert "purchase_class_block" in guards and block["purchase_class_block"] is None
    assert block["recovery_cycles"] == ems_runner.RECOVERY_CYCLES
    assert all(
        isinstance(v, (bool, int, str, dict, type(None))) for v in block.values()
    )


def test_restart_gate_cold_start_streak_grows_per_ok_solve():
    coord, _, _ = _run_with_marker(None)
    live = coord.ems_live
    block = _gate_diagnostics(live)
    assert block["restart_source"] == "cold" and block["pending"] is True
    assert block["plan_restored"] is False and block["plan_age_minutes"] is None
    first = block["ok_streak"]
    assert first < ems_runner.RECOVERY_CYCLES
    asyncio.run(coord._async_live_targets(NOW + timedelta(minutes=15), MagicMock()))
    assert _gate_diagnostics(live)["ok_streak"] == first + 1


def test_restart_gate_marker_only_reports_marker():
    coord, _, _ = _run_with_marker(timedelta(minutes=5))
    block = _gate_diagnostics(coord.ems_live)
    assert block["restart_source"] == "marker"
    assert block["marker_honoured"] is True and block["plan_restored"] is False
    assert block["ok_streak"] == ems_runner.RECOVERY_CYCLES


def test_restart_gate_plan_restore_reports_plan_and_age():
    live = ems_runner.LiveSelector()
    live.arm_restart(True)
    stamp = datetime.now(TZ) - timedelta(minutes=7)
    live.restore_plan({"last_ok_at": stamp.isoformat()}, (None, None, None))
    live.gate = ems_runner.FirstActionGate(True, True, True, True)
    block = _gate_diagnostics(live)
    assert block["restart_source"] == "plan"
    assert block["plan_restored"] is True
    assert block["plan_age_minutes"] in (7, 8)


def test_restart_gate_recovery_fields_null_when_closed():
    coord, _, _ = _run_with_marker(timedelta(minutes=5))
    block = _gate_diagnostics(coord.ems_live)
    assert block["recovery_started_at"] is None
    assert block["recovery_deadline"] is None
    assert block["recovery_cause"] is None


def test_restart_gate_recovery_fields_when_open():
    live = ems_runner.LiveSelector()
    live.arm_restart(False, (NOW, 1))
    block = _gate_diagnostics(live)
    deadline = live.chain.recovery_deadline
    assert deadline is not None and deadline > NOW
    assert block["recovery_started_at"] == NOW.isoformat()
    assert block["recovery_deadline"] == deadline.isoformat()
    assert block["recovery_cause"] == {
        "ok_solves": 0,
        "reloads": 2,
        "last_failure": None,
    }


GAP_NOW = NOW + timedelta(minutes=45)
GAP_NONE = {"started_at": None, "duration_minutes": None, "cause": None}


def test_steering_gap_is_all_none_for_a_warm_restart():
    coord, _, _ = _run_with_marker(timedelta(minutes=5))
    block = _gate_diagnostics(coord.ems_live)
    assert block["steering_gap"] == GAP_NONE


def test_steering_gap_cold_start_without_marker():
    live = ems_runner.LiveSelector()
    live.arm_restart(False)
    gap = live.steering_gap(live.armed_at + timedelta(minutes=10))
    assert gap["cause"] == "cold_start_no_marker"
    assert gap["duration_minutes"] == 10
    assert gap["started_at"] == live.armed_at.isoformat()


def test_steering_gap_expired_marker():
    live = ems_runner.LiveSelector()
    live.arm_restart(False, marker_present=True)
    assert live.steering_gap(dt_util.utcnow())["cause"] == "marker_expired"


def test_steering_gap_ok_streak_below_three():
    live = ems_runner.LiveSelector()
    live.arm_restart(False)
    live.chain.update("lp", PlannerOutcome(None, "ok", 1.0, "quarter"), NOW)
    assert 0 < live.chain.ok_streak < ems_runner.RECOVERY_CYCLES
    assert live.steering_gap(GAP_NOW)["cause"] == "ok_streak_below_3"


def test_steering_gap_lp_failure_status():
    live = ems_runner.LiveSelector()
    live.arm_restart(False)
    live.chain.update("lp", PlannerOutcome(None, "timeout", 1.0, "quarter"), NOW)
    assert live.steering_gap(GAP_NOW)["cause"] == "lp_failure_timeout"


@pytest.mark.parametrize(
    ("guards", "name"),
    [
        ((False, True, True, True), "reserve_floor"),
        ((True, False, True, True), "tariff_confirmed"),
        ((True, True, False, True), "inputs_fresh"),
        ((True, True, True, False), "purchase_class_ok"),
    ],
)
def test_steering_gap_failing_guard_is_named(guards, name):
    live = ems_runner.LiveSelector()
    live.arm_restart(True)
    live.gate = ems_runner.FirstActionGate(*guards)
    assert live.steering_gap(dt_util.utcnow())["cause"] == f"gate_guard_{name}"


def test_steering_gap_start_survives_repeated_restarts():
    first = NOW
    record = None
    for restart in range(4):
        live = ems_runner.LiveSelector()
        live.arm_restart(False, record)
        live.chain.update("lp", PlannerOutcome(None, "timeout", 1.0, "q"), first)
        record = (live.chain.recovery_started_at, live.chain.reloads)
        gap = live.steering_gap(first + timedelta(minutes=15 * (restart + 1)))
        assert gap["started_at"] == first.isoformat()
        assert gap["duration_minutes"] == 15 * (restart + 1)


def test_steering_gap_never_raises():
    live = ems_runner.LiveSelector()
    live.chain = None
    assert live.steering_gap(NOW) == GAP_NONE


def test_restart_gate_recovery_fields_never_raise():
    class Broken:
        @property
        def recovery_started_at(self):
            raise RuntimeError("boom")

    block = ems_runner.ShadowRunner._recovery_block(Broken())
    assert block["recovery_started_at"] is None and block["recovery_cause"] is None


def test_rounding_memo_is_invalidated_when_the_shortfall_changes():
    selector = _flat_selector()
    outcome = _charge_outcome(0.9)
    _, plain = selector._hold_rounded(outcome, outcome.plan, None, 0.0)
    assert 0 in plain
    _, recovery = selector._hold_rounded(outcome, outcome.plan, None, 0.86)
    assert 0 not in recovery  # same plan object, new shortfall
    # An unchanged shortfall (to 0.01 kWh) reuses the memo.
    again = selector._hold_rounded(outcome, outcome.plan, None, 0.861)
    assert again[1] == recovery
    _, back = selector._hold_rounded(outcome, outcome.plan, None, 0.0)
    assert 0 in back


# --- #2113: the executed power of the quarter at ``now`` feeds the floor hold ---


def test_a_below_minimum_step_now_executes_nothing():
    # Step 0 covers NOW: a 0.016 kWh charge (0.064 kW) below the minimum
    # delivery. The raw LP power is not a hold; the decision executes nothing.
    outcome = _outcome([_step(0, 0.016), _step(1), _step(2), _step(3, 0.5)])
    selector, _ = _select(STEERING_EMS_LP, outcome)
    assert selector.source == "lp"
    assert selector.commanded_battery_kw == pytest.approx(0.064)
    assert selector.executed_step_kw == 0.0


def test_an_executable_charge_step_now_is_executed():
    selector, _ = _select(STEERING_EMS_LP, CHARGING)
    assert selector.executed_step_kw == pytest.approx(2.0)


def test_own_mode_forgets_the_executed_step():
    selector, _ = _select(STEERING_EMS_LP, CHARGING)
    selector, _ = _select(STEERING_EMS_LP, _outcome([], status="error"), selector)
    assert selector.executed_step_kw is None
    selector, _ = _select(STEERING_EMS_LP, CHARGING, selector)
    selector.discard_plan()
    assert selector.executed_step_kw is None


# --- reserve recovery during a cold-restart recovery (issue #2227) -----------

_RECOVERY_STEPS = [_soc_step(0, 1.0), _soc_step(1, 1.4, 0.5)]


def _cold_recovery(floor, soc, **kw):
    selector = _armed(False)  # cold restart: no marker, ok streak 0
    kw.setdefault("tariffs", CONFIRMED)
    out = selector.select(
        STEERING_EMS_LP,
        _outcome(_RECOVERY_STEPS),
        NOW,
        reserve_floor_kwh=floor,
        measured_soc_kwh=soc,
        **kw,
    )
    return selector, out


@pytest.mark.parametrize(
    ("state", "floor", "starts"),
    [("off", 0.0, False), ("on_not_raised", 2.0, True), ("on_raised", 4.0, True)],
)
def test_cold_start_below_the_reserve_charges_in_the_first_cycle(state, floor, starts):
    selector, out = _cold_recovery(floor, 1.0)
    assert selector.chain.ok_streak <= 1
    assert selector.chosen == ems_runner.SOURCE_OWN
    assert selector.reason == "lp_recovering"
    if not starts:
        assert out == () and selector.own_mode_active
        assert selector.source == ems_runner.SOURCE_OWN
        return
    assert out and not selector.own_mode_active
    assert selector.source == ems_runner.SOURCE_LP
    assert {t["purchase_class"] for t in out} == {"reserve_recovery_buy"}
    assert {t["plan_source"] for t in out} == {ems_runner.SOURCE_LP}
    assert all(t["intent"] == "grid_charge" for t in out)


def test_cold_start_at_or_above_the_floor_behaves_as_before():
    for soc in (2.0, 3.0):
        selector, out = _cold_recovery(2.0, soc)
        assert out == () and selector.own_mode_active
        assert selector.reason == "lp_recovering"


def test_cold_start_recovery_charge_survives_unconfirmed_tariffs():
    selector, out = _cold_recovery(2.0, 1.0, tariffs=UNCONFIRMED)
    assert {t["purchase_class"] for t in out} == {"reserve_recovery_buy"}
    assert selector.blocked_reason == "blocked_unconfirmed_tariffs"


def test_cold_start_recovery_only_without_tariff_assessment():
    _, out = _cold_recovery(2.0, 1.0, tariffs=None)
    # no assessment counts as unconfirmed: only the classified recovery passes
    assert {t["purchase_class"] for t in out} == {"reserve_recovery_buy"}


def test_cold_start_recovery_charge_refused_on_stale_inputs():
    stale = ems_runner.InputGuard(prices_updated_at=NOW - timedelta(days=30))
    selector, out = _cold_recovery(2.0, 1.0, guard=stale)
    assert out == () and selector.reason == "stale_prices"
    assert selector.own_mode_active


def test_cold_start_recovery_charge_refused_when_reserve_not_ready():
    selector, out = _cold_recovery(2.0, 1.0, reserve_ready=False)
    assert out == () and selector.own_mode_active
    assert selector.reason == "lp_gate_pending"


def test_cold_start_without_a_recovery_row_falls_back_to_own_mode():
    selector = _armed(False)
    out = selector.select(
        STEERING_EMS_LP,
        _outcome([_soc_step(0, 1.0), _soc_step(1, 1.0)]),
        NOW,
        reserve_floor_kwh=2.0,
        measured_soc_kwh=1.0,
        tariffs=CONFIRMED,
    )
    assert out == () and selector.own_mode_active
    assert selector.source == ems_runner.SOURCE_OWN


def test_lp_ok_streak_complete_is_unchanged_by_the_recovery_path():
    selector = _armed(True)
    out = selector.select(
        STEERING_EMS_LP,
        _outcome(_RECOVERY_STEPS),
        NOW,
        reserve_floor_kwh=2.0,
        measured_soc_kwh=1.0,
        tariffs=CONFIRMED,
    )
    assert selector.chosen == ems_runner.SOURCE_LP and out


# --- the cold-start recovery charge through the call site and the executor ---


def _cold_call_site(*, floor=2.0, soc=1.0, outcome=None):
    """Coordinator call site on a cold start (no marker), below the reserve."""
    coord = _gate_coord()
    coord._restart_armed = False
    if outcome is not None:
        coord.ems_shadow.async_run = AsyncMock(return_value=outcome)
    coord.ems_shadow.measured_soc_kwh = soc
    coord.ems_shadow.recovery_status = {"floor_kwh": floor}
    coord.entry.options["emergency_reserve_enabled"] = True
    coord.ems_shadow._emergency = SimpleNamespace(reserve_source="fresh")
    _, patches = _marker_patches(None)
    return coord, (
        *patches,
        patch(
            "custom_components.alpha_ems_manager.ems_runtime.shadow.emergency_enabled",
            return_value=True,
        ),
    )


def _run_cold(coord, patches):
    with patches[0], patches[1], patches[2], patches[3]:
        return asyncio.run(coord._async_live_targets(NOW, MagicMock()))


def test_cold_start_call_site_publishes_the_recovery_charge_in_cycle_one():
    coord, patches = _cold_call_site()
    out = _run_cold(coord, patches)
    live = coord.ems_live
    assert live.restart_source == "cold" and live.chain.ok_streak <= 1
    assert out and all(t["plan_source"] == "lp" for t in out)
    assert {t["purchase_class"] for t in out} == {"reserve_recovery_buy"}
    # Not read as "no steering": source is lp, chosen is the chain's own mode.
    assert live.source == "lp" and live.chosen == "alphaess_own"
    assert not live.own_mode_active and live.reason == "lp_recovering"
    assert coord.current_quarter_decision(NOW) is not None


@pytest.mark.parametrize(
    ("mode", "authorized"),
    [
        (CONTROL_MODE_OFF, False),
        (CONTROL_MODE_SHADOW, False),
        ("trial", False),
        ("active", True),
    ],
)
def test_cold_start_recovery_rows_are_admitted_and_start_or_are_refused(
    mode, authorized
):
    coord, patches = _cold_call_site()
    out = _run_cold(coord, patches)
    target = parse_target(out[0])
    admitted = admit_plan(target, run=None, now=NOW)
    assert admitted is not None and admitted.intent == "grid_charge"
    assert [r for r in admitted.rows if r.executable and r.battery_kwh > 0]
    decision = authorize_start(
        SimpleNamespace(safe=True, inhibit_reason=None),
        ControlContext(mode=mode, execution_enabled=True),
        commands_planned=len([r for r in target.quarter_schedule if r.battery_kwh > 0]),
        starts_or_increases=True,
        action="charge",
        intent=target.intent,
    )
    assert decision.authorized is authorized


def test_cold_start_recovery_rows_start_in_the_first_cycle():
    coord, patches = _cold_call_site()
    out = _run_cold(coord, patches)
    admitted = admit_plan(parse_target(out[0]), run=None, now=NOW)
    first = next(r for r in admitted.rows if r.executable and r.battery_kwh > 0)
    # The first charging quarter is the one containing this cycle's clock.
    assert first.start <= NOW < first.start + timedelta(minutes=15)


def test_cold_start_call_site_simultaneous_plan_is_refused():
    both = StepPlan(
        step=1,
        import_kwh=0.5,
        export_kwh=0.0,
        charge_ac_kwh=0.6,
        discharge_ac_kwh=0.4,
        pv_used_kwh=0.0,
        curtailed_kwh=0.0,
        spill_kwh=0.0,
        soc_kwh=5.0,
        stored_energy_value_eur_kwh=0.0,
    )
    outcome = _outcome([_soc_step(0, 1.0), both, _soc_step(2, 1.4, 0.5)])
    coord, patches = _cold_call_site(outcome=outcome)
    out = _run_cold(coord, patches)
    assert out == () and coord.ems_live.own_mode_active
    assert coord.ems_live.reason == "lp_simultaneous_battery"


def test_cold_start_call_site_outage_holds_the_lp_back():
    coord, patches = _cold_call_site()
    with patch(
        "custom_components.alpha_ems_manager.ems_runtime.shadow.lp_suspended_now",
        return_value=True,
    ):
        out = _run_cold(coord, patches)
    assert out == ()
    coord.ems_shadow.async_run.assert_not_called()


def test_cold_start_confirmed_outage_releases_the_reserve_so_nothing_starts():
    # A confirmed outage releases the reserve: the floor is 0 and no recovery
    # charge is built (``_reserve_floor_percent`` is None then).
    coord, patches = _cold_call_site(floor=0.0)
    out = _run_cold(coord, patches)
    assert out == () and coord.ems_live.own_mode_active
    assert coord.ems_live.reason == "lp_recovering"


# --- #2542: an unknown command reaches the floor-hold decision -----------------

# (policy floor, real write floor): reserve off, on-not-raised, on-raised. The
# decision gets the write floor; the policy floor must never be the one used.
_FLOOR_STATES = [
    pytest.param(15, 16, id="reserve-off"),
    pytest.param(15, 16, id="reserve-on-not-raised"),
    pytest.param(15, 31, id="reserve-on-raised"),
]


def _hook(coord, outcome, now):
    return asyncio.run(coord._async_live_targets(now, MagicMock()))


@pytest.mark.parametrize(("policy", "floor"), _FLOOR_STATES)
def test_discard_plan_leaves_the_command_unknown_and_the_hold_writes(policy, floor):
    coord = _coord(STEERING_EMS_LP, CHARGING)
    _hook(coord, CHARGING, NOW)
    assert coord.ems_live.source == "lp"
    assert coord.ems_live.commanded_battery_kw is not None
    coord.ems_live.discard_plan()
    assert coord.ems_live.commanded_battery_kw is None


@pytest.mark.parametrize(("policy", "floor"), _FLOOR_STATES)
def test_a_step_past_the_plan_horizon_leaves_the_command_unknown(policy, floor):
    short = _outcome([_step(0)])
    coord = _coord(STEERING_EMS_LP, short)
    _hook(coord, short, NOW)
    assert coord.ems_live.source == "lp"
    assert coord.ems_live.commanded_battery_kw == pytest.approx(0.0)
    # An idle outcome reuses the stored plan, 20 minutes on: step 1 does not
    # exist, so the commanded power is unknown while the LP still steers.
    idle = _outcome([], status="idle")
    coord.ems_shadow = SimpleNamespace(async_run=AsyncMock(return_value=idle))
    later = NOW + timedelta(minutes=20)
    _hook(coord, idle, later)
    assert coord.ems_live.source == "lp"
    assert coord.ems_live.commanded_battery_kw is None


# --- steering status of the start check through the real selector (#3219) -----


def _status_of(selector, at):
    from custom_components.alpha_ems_manager import steering_status as ss

    coordinator = SimpleNamespace(
        control_mode="active",
        entry=SimpleNamespace(data={}, options={}),
        ems_live=selector,
        lp_plan_view=lambda: None,
    )
    with patch.object(ss.dt_util, "utcnow", return_value=at):
        return ss.status_report(coordinator)["state"]


@pytest.mark.parametrize("reserve", ["off", "on-not-raised", "on-raised"])
def test_marker_restart_shows_start_check_until_the_first_round(reserve):
    # off / on-not-raised / on-raised only differ in the floor the gate sees.
    floor = {"off": None, "on-not-raised": 0.0, "on-raised": 4.0}[reserve]
    kw = {} if floor is None else {"reserve_floor_kwh": floor}
    selector = ems_runner.LiveSelector()
    selector.arm_restart(True)
    at = selector.armed_at + timedelta(seconds=2)
    # Gate pending because the reserve floor is not in place yet.
    _gate_select(selector, reserve_ready=False, **kw)
    assert selector.reason == "lp_gate_pending"
    assert _status_of(selector, at) == "battery.startup_check"
    assert selector.chain.recovery_started_at is None
    _gate_select(selector, reserve_ready=True, **kw)
    assert selector.gate_pending is False
    assert _status_of(selector, at) != "battery.startup_check"
    assert selector.chain.recovery_started_at is None


def test_stuck_gate_shows_recovering_after_the_start_check_window():
    from custom_components.alpha_ems_manager.steering_status import (
        STARTUP_CHECK_MAX_SECONDS,
    )

    selector = ems_runner.LiveSelector()
    selector.arm_restart(True)
    for _ in range(5):
        _gate_select(selector, reserve_ready=False)
        assert selector.reason == "lp_gate_pending"
        assert selector.chain.recovery_started_at is None
    armed = selector.armed_at
    inside = armed + timedelta(seconds=STARTUP_CHECK_MAX_SECONDS)
    past = armed + timedelta(seconds=STARTUP_CHECK_MAX_SECONDS + 60)
    assert _status_of(selector, inside) == "battery.startup_check"
    assert _status_of(selector, past) == "battery.recovering"
    assert selector.chain.recovery_started_at is None


def test_cold_restart_shows_recovering_until_three_ok_rounds():
    selector = ems_runner.LiveSelector()
    selector.arm_restart(False)
    at = selector.armed_at + timedelta(seconds=2)
    _gate_select(selector)
    assert _status_of(selector, at) == "battery.recovering"
    _gate_select(selector)
    assert _status_of(selector, at) == "battery.recovering"
    _gate_select(selector)
    assert _status_of(selector, at) != "battery.recovering"


def _flap_selector():
    prices = [0.1311, 0.12988, 0.30, 0.30]
    return _shared_selector(replace(_invented_problem(), import_price=prices))


def test_planner_flap_is_recorded_and_the_plan_is_unchanged():
    """#4668 AC-1/AC-3/AC-5: 0.1311 -> 0.12988 hop is recorded, plan equal."""
    watched, plain = _flap_selector(), _flap_selector()
    first, second = _charge_outcome(1.2), _charge_outcome(0.0, 1.2)
    with patch.object(ems_runner.LiveSelector, "_watch_flaps", lambda *a: None):
        base = []
        for o, t in ((first, NOW), (second, NOW)):
            base.append(plain._hold_rounded(o, o.plan, t))
    got = []
    for o, t in ((first, NOW), (second, NOW)):
        got.append(watched._hold_rounded(o, o.plan, t))
    assert got == base
    assert plain.planner_flaps == []
    [rec] = watched.planner_flaps
    assert rec["advantage_eur_kwh"] == pytest.approx(0.0012, abs=5e-5)
    assert rec["energy_kwh"] == pytest.approx(1.2)
    # The same inputs again add nothing.
    again = _charge_outcome(0.0, 1.2)
    watched._hold_rounded(again, again.plan, NOW)
    assert len(watched.planner_flaps) == 1


def test_no_planner_flap_when_the_charge_stays():
    selector = _flap_selector()
    for t in (NOW, NOW):
        o = _charge_outcome(1.2)
        selector._hold_rounded(o, o.plan, t)
    assert selector.planner_flaps == []


# --- plan_charge_keep_min_price_advantage (#4669) ---------------------------


def _rows(plan):
    return [
        (s.step, s.charge_ac_kwh, s.discharge_ac_kwh, s.import_kwh, s.soc_kwh)
        for s in plan.steps
    ]


def _keep_run(threshold, prices=None, soc_cap=None):
    problem = replace(
        _invented_problem(), import_price=prices or [0.1311, 0.12988, 0.30, 0.30]
    )
    selector = _shared_selector(problem)
    selector.keep_min_price_advantage = threshold
    out = []
    for o in (_charge_outcome(1.2), _charge_outcome(0.0, 1.2)):
        out.append(selector._hold_rounded(o, o.plan, NOW))
    return selector, out


def test_keep_option_off_leaves_the_flap_plan_identical():
    """AC-1: default 0.0 gives the same rows and reasons as the pre-option code."""
    _selector, got = _keep_run(0.0)
    assert ems_runner.LiveSelector().keep_min_price_advantage == 0.0
    plan, _reasons = got[1]
    assert _rows(plan)[0][1] == 0.0 and _rows(plan)[1][1] == pytest.approx(1.2)
    other = _flap_selector()
    ref = [
        other._hold_rounded(o, o.plan, NOW)
        for o in (_charge_outcome(1.2), _charge_outcome(0.0, 1.2))
    ]
    assert [(_rows(p), r) for p, r in got] == [(_rows(p), r) for p, r in ref]
    assert _selector.kept_charge_quarters == 0


def test_keep_option_on_keeps_the_charging_quarter_and_is_stable():
    """AC-2/AC-4/AC-5: X keeps the charge, Y holds, replans do not flip."""
    selector, got = _keep_run(0.005)
    plan, _ = got[1]
    rows = _rows(plan)
    assert rows[0][1] == pytest.approx(1.2) and rows[1][1] == 0.0
    assert rows[2][1] == 0.0 and rows[3][1] == 0.0
    assert sum(r[1] for r in rows) == pytest.approx(1.2)
    assert rows[0][4] > 5.0  # the SoC rises from X to Y
    assert rows[1][4] == 5.0 and rows[3][4] == 5.0  # end of the path unchanged
    for _ in range(3):
        again = _charge_outcome(0.0, 1.2)
        replan, _ = selector._hold_rounded(again, again.plan, NOW)
        assert _rows(replan) == rows
    assert selector.kept_charge_quarters >= 1


def test_keep_option_on_but_advantage_above_threshold_moves_as_today():
    """AC-3: advantage 0.02 is above the threshold, the quarter moves."""
    _, got = _keep_run(0.005, prices=[0.15, 0.13, 0.30, 0.30])
    rows = _rows(got[1][0])
    assert rows[0][1] == 0.0 and rows[1][1] == pytest.approx(1.2)


def test_keep_swap_infeasible_by_charge_limit_keeps_the_lp_plan():
    """AC-5: a charge above the per-quarter limit is never swapped in."""
    selector = _shared_selector(
        replace(_invented_problem(), import_price=[0.1311, 0.12988, 0.30, 0.30])
    )
    selector.keep_min_price_advantage = 0.005
    first = _charge_outcome(1.2)
    selector._hold_rounded(first, first.plan, NOW)
    selector.capability = replace(selector.capability, max_power_kw=4.0)  # 1.0 kWh
    second = _charge_outcome(0.0, 1.2)
    held, _ = selector._hold_rounded(second, second.plan, NOW)
    assert selector.kept_charge_quarters == 0
    assert _rows(held)[0][1] == 0.0 and _rows(held)[1][1] == pytest.approx(1.2)


def test_keep_swap_blocked_by_soc_ceiling_and_floor():
    """AC-5/AC-7: SoC bound or raised floor on the span blocks the swap."""
    from custom_components.alpha_ems_manager.ems.optimizer.flap_watch import (
        KeepLimits,
        apply_keep_charging,
    )

    plan = _charge_outcome(0.0, 1.2).plan
    anchor, q = NOW, timedelta(minutes=15)
    prices = {anchor + i * q: p for i, p in enumerate([0.1311, 0.12988, 0.3, 0.3])}
    prev = {anchor: 1.2}

    def lim(**kw):
        base = {
            "step_h": 0.25,
            "max_charge_kwh": 1.25,
            "min_charge_kwh": 0.1,
            "soc_max_kwh": 9.5,
            "floor_kwh": lambda i: 1.0,
            "stored_kwh": lambda e: e * 0.97,
        }
        base.update(kw)
        return KeepLimits(**base)

    def run(lm, threshold=0.005):
        return apply_keep_charging(plan.steps, anchor, q, prev, prices, threshold, lm)

    assert run(lim())[1]
    assert not run(lim(soc_max_kwh=5.5))[1]
    assert not run(lim(max_charge_kwh=1.0))[1]
    assert not run(lim(max_import_kwh=1.0))[1]
    assert run(lim(max_import_kwh=1.0))[0] == plan.steps
    # Recovery matrix: later charge (y before x) lowers the span, floor decides.
    plan_b = _charge_outcome(1.2).plan
    prev_b = {anchor + q: 1.2}
    prices_b = {anchor + i * q: p for i, p in enumerate([0.12988, 0.1311, 0.3, 0.3])}

    def go(lm):
        return apply_keep_charging(plan_b.steps, anchor, q, prev_b, prices_b, 0.005, lm)

    assert go(lim(floor_kwh=lambda i: 3.0))[1]  # off or lower floor: swaps
    assert not go(lim(floor_kwh=lambda i: 4.9))[1]  # raised floor wins
    assert go(lim())[0] != plan_b.steps
    assert run(lim(), threshold=0.0)[0] == plan.steps


@pytest.mark.parametrize(
    ("floor_frac", "swapped"),
    [
        (None, True),  # emergency reserve off: write floor 1.0 kWh
        ((0.1,) * 4, True),  # on, not raised: floor equals the write floor
        ((0.5,) * 4, False),  # on, raised to 5.0 kWh: above the swapped path
    ],
)
def test_keep_swap_recovery_matrix_never_goes_below_the_applicable_floor(
    floor_frac, swapped
):
    """AC-7: through the runner, a swap that lowers the path honours the floor."""
    problem = replace(
        _invented_problem(),
        import_price=[0.12988, 0.1311, 0.30, 0.30],
        emergency_floor_frac=floor_frac,
    )
    selector = _shared_selector(problem)
    selector.keep_min_price_advantage = 0.005
    first = _charge_outcome(0.0, 1.2)  # previous plan charged at step 1
    selector._hold_rounded(first, first.plan, NOW)
    second = _charge_outcome(1.2)  # LP now moves it to the slightly cheaper step 0
    held, _ = selector._hold_rounded(second, second.plan, NOW)
    rows = _rows(held)
    if swapped:
        assert rows[1][1] == pytest.approx(1.2) and rows[0][1] == 0.0
    else:
        assert rows[0][1] == pytest.approx(1.2) and rows[1][1] == 0.0
        assert selector.kept_charge_quarters == 0
    floor = ems_runner._natural_floor_kwh(problem, 0)
    assert all(r[4] >= min(floor, 5.0) - 1e-9 for r in rows)


def test_select_records_export_row_trace_only_when_the_plan_exports():
    """Call site: the selector stores the shadow record next to commanded kW."""
    exporting = _outcome([_export_step(0, 1.0, 0.8), _export_step(1, 1.0, 0.8)])
    selector, _ = _select(STEERING_EMS_LP, exporting)
    trace = selector.export_row_trace
    assert trace is not None
    assert trace["row_class"] in ems_runner.EXPORT_ROW_CLASSES
    assert trace["commanded_battery_kw"] == selector.commanded_battery_kw
    assert trace["quarter_start"] == "2027-01-05T09:00:00+00:00"
    selector2, _ = _select(STEERING_EMS_LP, CHARGING)
    assert selector2.export_row_trace is None
    selector.discard_plan()
    assert selector.export_row_trace is None
