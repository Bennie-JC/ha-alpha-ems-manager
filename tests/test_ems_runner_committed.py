"""Committed-step samples kept by the shadow runner (in memory, never sent)."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
from datetime import timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.insight.battery_flow_meter import (
    BatteryFlowMeter,
    resolve_quarter_measurement,
)
from custom_components.alpha_ems_manager.ems.optimizer.result import StepPlan
from custom_components.alpha_ems_manager.ems.planner import committed as committed_mod
from custom_components.alpha_ems_manager.ems.planner.timing import STATUS_OK

from .test_ems_shadow_comparisons import _lp_solver
from .test_ems_shadow_runner import NOW, _coordinator, _view

SLOT = ems_runner._quarter_floor(NOW) + timedelta(minutes=15)


def _run(coord, view, now=NOW):
    return asyncio.run(coord.ems_shadow.async_run(coord, now, view))


def _by_source(coord):
    return {s.sample.source: s for s in coord.ems_shadow.committed_samples}


def test_one_sample_per_source_with_sequence_one():
    coord = _coordinator(_lp_solver)
    _run(coord, _view())
    got = _by_source(coord)
    assert set(got) == {"lp", "baseline"}
    assert len(coord.ems_shadow.committed_samples) == 2
    assert all(s.sequence == 1 for s in got.values())
    assert all(s.sample.slot_start == SLOT for s in got.values())


def test_second_run_same_slot_replaces_with_higher_sequence():
    coord = _coordinator(_lp_solver)
    _run(coord, _view())
    _run(coord, _view(), NOW + timedelta(minutes=3))
    samples = coord.ems_shadow.committed_samples
    assert len(samples) == 2
    assert {s.sequence for s in samples} == {2}
    assert coord.ems_shadow._sequence == 2


def _outcome_coord(status, plan):
    coord = _coordinator(_lp_solver)
    outcome = SimpleNamespace(
        status=status,
        plan=plan,
        trigger=None,
        solve_ms=1.0,
        reason=None,
        horizon_fallback=False,
        retry_after_s=None,
    )
    coord.ems_shadow.loop = SimpleNamespace(step=lambda now, inputs: outcome)
    return coord


@pytest.mark.parametrize(
    "status", ["timeout", "error", "infeasible", "no_solver", "idle"]
)
def test_non_ok_status_records_nothing(status):
    coord = _outcome_coord(status, _lp_solver(SimpleNamespace(steps=96), 1.0))
    _run(coord, _view())
    assert coord.ems_shadow.committed_samples == []
    assert coord.ems_shadow._sequence == 0


def test_ok_without_plan_records_nothing():
    coord = _outcome_coord(STATUS_OK, None)
    _run(coord, _view())
    assert coord.ems_shadow.committed_samples == []
    assert coord.ems_shadow._sequence == 0


def test_baseline_inputs_match_the_problem_at_slot_one(monkeypatch):
    captured = {}
    real = committed_mod.committed_steps

    def spy(inputs, **kw):
        captured["i"] = inputs
        return real(inputs, **kw)

    coord = _coordinator(_lp_solver)
    monkeypatch.setattr(ems_runner, "committed_steps", spy)
    out = _run(coord, _view())
    c = captured["i"]
    snap = ems_runner.snapshot_from_refresh(coord, NOW, _view())
    problem = ems_runner.build_problem_inputs(snap).inputs.problem
    assert c.load_kwh == problem.load_kwh[1]
    assert c.pv_kwh == problem.pv_kwh[1]
    assert c.import_price_eur_kwh == problem.import_price[1]
    assert c.export_price_eur_kwh == problem.export_price[1]
    assert c.wear_eur_per_dc_kwh == problem.battery.wear_eur_per_dc_kwh
    assert c.soc_start_kwh == out.plan.steps[0].soc_kwh
    # Hand-computed baseline: load 0.2 > pv 0.1, so the battery covers 0.1 kWh.
    base = _by_source(coord)["baseline"].sample
    assert base.slot_start == SLOT
    assert base.import_kwh == pytest.approx(0.0)


def test_runner_construction():
    a, b = ems_runner.ShadowRunner(), ems_runner.ShadowRunner()
    assert a.committed_samples is not b.committed_samples
    assert a._sequence == 0
    with pytest.raises(TypeError):
        ems_runner.ShadowRunner(_sequence=3)


def test_failing_committed_steps_does_not_break_run(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(ems_runner, "committed_steps", boom)
    coord = _coordinator(_lp_solver)
    out = _run(coord, _view())
    assert out.plan is not None
    assert coord.ems_shadow.committed_samples == []
    assert coord.ems_shadow._sequence == 0


def _seed(coord, age):
    """An old committed sample, ``age`` before the slot of the next run."""
    seeded = _coordinator(_lp_solver)
    _run(seeded, _view())
    old = [
        dataclasses.replace(
            x, sample=dataclasses.replace(x.sample, slot_start=SLOT - age)
        )
        for x in seeded.ems_shadow.committed_samples
    ]
    coord.ems_shadow.committed_samples = old
    return old


def test_samples_older_than_three_days_are_dropped():
    coord = _coordinator(_lp_solver)
    _seed(coord, timedelta(days=3, minutes=15))
    _run(coord, _view())
    slots = {s.sample.slot_start for s in coord.ems_shadow.committed_samples}
    assert slots == {SLOT}
    assert len(coord.ems_shadow.committed_samples) == 2


def test_samples_within_three_days_are_kept():
    coord = _coordinator(_lp_solver)
    _seed(coord, timedelta(days=2))
    _run(coord, _view())
    assert len(coord.ems_shadow.committed_samples) == 4


def test_only_lp_and_baseline_are_recorded_and_the_lp_step_sets_the_edge_value(
    monkeypatch,
):
    """#638: no DP sample; the stored-energy value comes from the LP step."""
    seen = []
    real = committed_mod.committed_steps

    def spy(inputs, **kw):
        seen.append((inputs.soc_value_eur_per_kwh, "dp" in kw))
        return real(inputs, **kw)

    monkeypatch.setattr(ems_runner, "committed_steps", spy)
    coord = _coordinator(_lp_solver)
    _run(coord, _view())
    assert seen == [(0.05, False)]
    assert set(_by_source(coord)) == {"lp", "baseline"}


def test_flex_load_comes_from_the_booked_slot_of_the_plan(monkeypatch):
    captured = {}
    real = committed_mod.committed_steps

    def spy(inputs, **kw):
        captured["i"] = inputs
        return real(inputs, **kw)

    coord = _coordinator(_lp_solver)
    monkeypatch.setattr(ems_runner, "committed_steps", spy)
    runner = coord.ems_shadow
    plan = SimpleNamespace(
        steps=[SimpleNamespace(soc_kwh=1.0, stored_energy_value_eur_kwh=0.1)] * 2,
        loads={"boiler": (1.0, 2.0, 40.0), "ev": (4.0, 8.0, 80.0)},
    )
    problem = SimpleNamespace(
        step_h=0.25,
        load_kwh=[0.2] * 3,
        pv_kwh=[0.0] * 3,
        import_price=[0.3] * 3,
        export_price=[0.1] * 3,
        soc0_kwh=1.0,
        battery=SimpleNamespace(
            bands=[SimpleNamespace(eta_charge=1.0, eta_discharge=1.0)],
            wear_eur_per_dc_kwh=0.0,
            capacity_kwh=10.0,
            min_soc_frac=0.0,
            max_soc_frac=1.0,
            max_charge_kw=4.0,
            max_discharge_kw=4.0,
        ),
    )
    monkeypatch.setattr(ems_runner, "window_summary", lambda *a: None)
    monkeypatch.setattr(ems_runner, "summary_from_plan", lambda p: None)
    with contextlib.suppress(Exception):  # stubbed summary is unusable downstream
        runner._record_committed(SimpleNamespace(problem=problem), plan, NOW, _view())
    # slot k=1: (2 + 8) kW * 0.25 h; a window sum would give 130 * 0.25
    assert captured["i"].flex_load_kwh == pytest.approx(2.5)


def _real_step_solver(import_kwh, export_kwh, discharge_kwh):
    def solver(problem, limit):
        steps = tuple(
            StepPlan(
                step=t,
                import_kwh=import_kwh,
                export_kwh=export_kwh,
                charge_ac_kwh=0.0,
                discharge_ac_kwh=discharge_kwh,
                pv_used_kwh=0.0,
                curtailed_kwh=0.0,
                spill_kwh=0.0,
                soc_kwh=5.0,
                stored_energy_value_eur_kwh=0.05,
            )
            for t in range(problem.steps)
        )
        return SimpleNamespace(
            steps=steps,
            end_soc_kwh=5.0,
            breakdown=SimpleNamespace(total_eur=1.0),
            status="optimal",
        )

    return solver


@pytest.mark.parametrize(
    ("import_kwh", "export_kwh", "discharge_kwh", "expected"),
    [(0.1, 0.0, 0.0, True), (0.0, 0.3, 1.0, False)],
    ids=["hold_counts", "export_does_not"],
)
def test_runner_records_the_no_command_flag_and_counts_it_in_diagnostics(
    import_kwh, export_kwh, discharge_kwh, expected
):
    """#2482: the plan call site feeds the flag, import and local day."""
    coord = _coordinator(_real_step_solver(import_kwh, export_kwh, discharge_kwh))
    _run(coord, _view())
    runner = coord.ems_shadow
    slot = ems_runner._quarter_floor(NOW)
    record = runner.plan_execution._planned[slot]
    assert record.no_command is expected
    assert record.import_kwh == import_kwh
    assert record.battery_kwh == -discharge_kwh
    assert record.day == slot.astimezone(_view().tz).date()
    # a battery discharge of 4 kW against the plan, then the quarter closes
    # the energy comes from the flow meter, never from the instant samples
    meter = BatteryFlowMeter(slot.tzinfo)
    for m in range(16):
        moment = slot + timedelta(minutes=m)
        meter.add_sample(moment, -4000.0)
        runner.plan_execution.sample(moment, 0.0, 4000.0)
    runner.plan_execution.close(slot + timedelta(minutes=15))
    measured = resolve_quarter_measurement(meter.closed_quarter(slot), 0.8)
    runner.plan_execution.resolve(slot, *measured)
    days = runner.diagnostics()["plan_execution"]["hold_divergence"]["days"]
    if expected:
        assert days[record.day.isoformat()]["quarters"] == 1
        assert days[record.day.isoformat()]["battery_divergent_quarters"] == 1
    else:
        assert days == {}


@pytest.mark.parametrize(
    ("discharge_w", "divergent"), [(400.0, 0), (4000.0, 1)], ids=["matching", "4kw"]
)
def test_runner_self_consume_row_ignores_sustained_power_but_not_energy_gap(
    discharge_w, divergent
):
    """#2863: real plan row, self-consume discharge of 0.1 kWh planned."""
    base = _real_step_solver(0.0, 0.0, 0.1)

    def solver(problem, limit):
        plan = base(problem, limit)
        plan.simultaneous_steps = ()  # the real LP plan carries it
        return plan

    coord = _coordinator(solver)
    _run(coord, _view())
    runner = coord.ems_shadow
    slot = ems_runner._quarter_floor(NOW)
    record = runner.plan_execution._planned[slot]
    assert record.action == "self_consume"
    assert record.no_command is True
    meter = BatteryFlowMeter(slot.tzinfo)
    for m in range(16):
        moment = slot + timedelta(minutes=m)
        meter.add_sample(moment, -discharge_w)
        runner.plan_execution.sample(moment, 0.0, discharge_w)
    runner.plan_execution.close(slot + timedelta(minutes=15))
    runner.plan_execution.resolve(
        slot, *resolve_quarter_measurement(meter.closed_quarter(slot), 0.8)
    )
    days = runner.diagnostics()["plan_execution"]["hold_divergence"]["days"]
    day = days[record.day.isoformat()]
    assert day["quarters"] == 1
    assert day["battery_divergent_quarters"] == divergent


# --- #3559 / #3560: steering at the real plan call site --------------------


def _steered_coord(own_mode, reason=None, solver=None, held_readback=None):
    coord = _coordinator(solver or _real_step_solver(0.0, 0.0, 1.0))
    coord.ems_live = SimpleNamespace(own_mode_active=own_mode, reason=reason)
    coord.read_soc_percent = lambda: 50.0
    coord.backup_reserve = SimpleNamespace(fresh_readback_pct=lambda: held_readback)
    return coord


@pytest.mark.parametrize(
    ("own_mode", "reason", "steering", "native"),
    [
        (False, None, "lp", False),
        (True, "plan_missing", "own_mode", True),
        (True, "modelled_prices_only", "own_mode", True),
        (True, "lp_gate_pending", "recovery_gate", True),
        (True, "lp_recovering", "recovery_gate", True),
    ],
)
def test_ok_cycle_books_native_unless_the_lp_steers(own_mode, reason, steering, native):
    coord = _steered_coord(own_mode, reason, held_readback=60.0)
    _run(coord, _view())
    execution = coord.ems_shadow.plan_execution
    slot = ems_runner._quarter_floor(NOW)
    record = execution._planned[slot]
    assert (record.action == "native") is native
    assert record.action != "hold"
    assert execution.steering_of(slot) == (steering, True)


@pytest.mark.parametrize(
    ("readback", "expected"), [(60.0, True), (50.0, True), (40.0, False), (None, None)]
)
def test_battery_held_follows_the_fresh_readback(readback, expected):
    coord = _steered_coord(True, "plan_missing", held_readback=readback)
    _run(coord, _view())
    slot = ems_runner._quarter_floor(NOW)
    assert coord.ems_shadow.plan_execution.steering_of(slot)[1] is expected


@pytest.mark.parametrize("status", ["timeout", "idle", "error"])
def test_cycle_without_a_solve_outcome_still_notes_steering(status):
    coord = _outcome_coord(status, None)
    coord.ems_live = SimpleNamespace(own_mode_active=True, reason="plan_missing")
    coord.read_soc_percent = lambda: 50.0
    coord.backup_reserve = SimpleNamespace(fresh_readback_pct=lambda: 70.0)
    _run(coord, _view())
    execution = coord.ems_shadow.plan_execution
    slot = ems_runner._quarter_floor(NOW)
    assert slot not in execution._planned
    assert execution.steering_of(slot) == ("own_mode", True)
    key = slot.astimezone(_view().tz).strftime("%H:%M")
    day = slot.astimezone(_view().tz).date().isoformat()
    rows = ems_runner.missing_history_rows(
        None, day, _view().tz, steering_of=execution.steering_of
    )
    assert rows[key]["steering"] == "own_mode" and rows[key]["battery_held"] is True
    assert rows[key]["planned_action"] is None


def test_plan_call_passes_the_hold_value_of_step_zero(monkeypatch):
    monkeypatch.setattr(ems_runner, "hold_value_eur", lambda problem, plan, k: 0.09 + k)
    coord = _steered_coord(False)
    _run(coord, _view())
    slot = ems_runner._quarter_floor(NOW)
    assert coord.ems_shadow.plan_execution._planned[slot].hold_value_eur_kwh == 0.09


# --- #3527: hold_leak gets the write floor and the raise state ---------------


@pytest.mark.parametrize(
    ("discharge_floor", "raised", "expected_floor", "expected_active"),
    [
        (None, None, 15.0, False),  # emergency reserve off
        (35.0, None, 35.0, False),  # on, not raised
        (35.0, 35, 35.0, True),  # on, raised
    ],
    ids=["emergency_off", "on_not_raised", "on_raised"],
)
def test_sample_gets_the_write_floor_not_the_policy_floor(
    discharge_floor, raised, expected_floor, expected_active
):
    coord = _coordinator(_lp_solver)
    reserve = SimpleNamespace(
        # The policy floor differs from the write floor on purpose.
        effective_min_soc_percent=22.0,
        write_floor_percent=expected_floor,
        discharge_floor_percent=discharge_floor,
    )
    coord.data = {"battery_plan": SimpleNamespace(reserve=reserve)}
    coord.backup_reserve = SimpleNamespace(financial_raised_level=raised)
    coord.read_soc_percent = lambda: 60.0
    coord.read_flows = lambda: SimpleNamespace(
        battery_charge_w=0.0, battery_discharge_w=500.0
    )
    runner = coord.ems_shadow
    seen = {}

    def _spy(*args, **kwargs):
        seen.update(kwargs)

    runner.plan_execution.sample = _spy
    runner.feed_net_return(coord, NOW, _view())
    assert seen["reserve_pct"] == expected_floor
    assert seen["reserve_pct"] != 22.0
    assert seen["hold_active"] is expected_active


def test_sample_passes_none_when_floor_and_raise_state_are_unreadable():
    coord = _coordinator(_lp_solver)
    coord.data = {}
    coord.backup_reserve = SimpleNamespace()
    coord.read_soc_percent = lambda: 60.0
    coord.read_flows = lambda: SimpleNamespace(
        battery_charge_w=0.0, battery_discharge_w=500.0
    )
    seen = {}
    coord.ems_shadow.plan_execution.sample = lambda *a, **k: seen.update(k)
    coord.ems_shadow.feed_net_return(coord, NOW, _view())
    assert seen["reserve_pct"] is None
    assert seen["hold_active"] is None


def test_runner_passes_the_view_zone_so_daily_not_executed_uses_the_local_day():
    """#4446: 00:07 local (UTC+1) is still the previous UTC date."""
    now = NOW.replace(hour=0, minute=7)
    coord = _coordinator(_real_step_solver(0.0, 0.0, 1.0))
    _run(coord, _view(), now)
    runner = coord.ems_shadow
    slot = ems_runner._quarter_floor(now)
    assert slot.date() != slot.astimezone(_view().tz).date()
    meter = BatteryFlowMeter(slot.tzinfo)
    for m in range(16):
        moment = slot + timedelta(minutes=m)
        meter.add_sample(moment, 0.0)
        runner.plan_execution.sample(moment, 0.0, 0.0)
    runner.plan_execution.close(slot + timedelta(minutes=15))
    runner.plan_execution.resolve(
        slot, *resolve_quarter_measurement(meter.closed_quarter(slot), 0.8)
    )
    block = runner.diagnostics()["plan_execution"]["daily_not_executed"]
    assert block["day"] == slot.astimezone(_view().tz).date().isoformat()
    assert block["discharge"]["planned_quarters"] == 1
    assert block["discharge"]["not_executed_quarters"] == 1
    # The totals are capped with the SoC path (#5198): this rig feeds no SoC, so
    # the capped gap is unknown, never the raw sum, which still counts the quarter.
    assert block["discharge"]["gap_kwh"] is None
    assert block["discharge"]["gap_reason"] == "cap_unknown"
    assert block["discharge"]["gap_raw_kwh"] == 1.0


def test_runner_books_the_admitted_target_and_keeps_the_lp_row_apart(monkeypatch):
    """#5194: the plan call site reads the published execution report."""
    coord = _coordinator(_real_step_solver(0.0, 0.0, 1.0))
    slot = ems_runner._quarter_floor(NOW)
    # The re-solved LP row of the quarter is a self-consume row (non-default).
    monkeypatch.setattr(
        ems_runner,
        "plan_to_quarter_rows",
        lambda *a, **k: [
            SimpleNamespace(
                action="self_consume", grid_export_target_kwh=0.0, battery_kwh=-0.4
            )
        ],
    )
    coord.data = {
        "control": {
            "execution": {
                "state": "running",
                "quarter": {"intent": "net_export"},
                "admitted_plan": {
                    "rows": [
                        {
                            "start": slot.isoformat(),
                            "end": (slot + timedelta(minutes=15)).isoformat(),
                            "battery_kwh": 0.75,
                            "executable": True,
                        }
                    ]
                },
            }
        }
    }
    _run(coord, _view())
    record = coord.ems_shadow.plan_execution._planned[slot]
    assert record.action == "export"
    assert record.battery_kwh == -0.75
    assert record.lp_row_kwh == -1.0
    assert record.lp_row_action == "self_consume"
    assert record.first_action == "self_consume"
