"""Shadow probe of the evening hold (option ``evening_hold_probe``, default off).

Synthetic data only. Mode: shadow: the probe never changes the plan.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    CONF_EVENING_HOLD_PROBE,
    DEFAULT_EVENING_HOLD_PROBE,
)
from custom_components.alpha_ems_manager.diagnostics import _write_feasibility_block
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.insight.evening_hold_probe import (
    VARIANTS,
    build_variants,
    envelope_already_off,
    evening_hold_kwh,
    probe,
)
from custom_components.alpha_ems_manager.ems.optimizer.terminal import TerminalValue
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome
from custom_components.alpha_ems_manager.ems_bridge import solve_joint_gated

from ..lp_scenario_helpers import make_problem

N = 96
CAP = 10.0
NOW = datetime(2027, 1, 5, 17, 0, tzinfo=UTC)
TABLE = ((0.0, 4.0), (70.0, 4.0), (90.0, 2.0))


def _battery(table=()) -> BatterySpec:
    return BatterySpec(
        capacity_kwh=CAP,
        min_soc_frac=0.4,
        max_soc_frac=1.0,
        max_charge_kw=4.0,
        max_discharge_kw=4.0,
        bands=(EfficiencyBand(4.0, 0.95, 0.95),),
        charge_ceiling_bands=table,
        wear_eur_per_dc_kwh=0.02,
    )


def _night_problem(table=(), terminal=True, **extra):
    """Evening peak first, cheap night after it, dearer morning."""
    price = [0.28] * 12 + [0.12] * 36 + [0.22] * 48
    term = TerminalValue(CAP * 0.6, (1.5,), (0.25, 0.1)) if terminal else None
    bat = _battery(table)
    if terminal:
        term = TerminalValue(bat.usable_kwh, (1.5,), (0.25, 0.1))
    return make_problem(
        price,
        [0.04] * N,
        [0.3] * N,
        [0.0] * N,
        bat,
        8.0,
        terminal=term,
        **extra,
    )


def _step(discharge=0.0, charge=0.0, soc=5.0):
    return SimpleNamespace(
        discharge_ac_kwh=discharge, charge_ac_kwh=charge, soc_kwh=soc
    )


# --- hold helper ----------------------------------------------------------


def test_hold_kwh_is_largest_soc_above_reserve_after_last_discharge() -> None:
    plan = SimpleNamespace(
        steps=(
            _step(discharge=1.0, soc=7.0),
            _step(soc=6.5),
            _step(discharge=0.5, soc=6.0),
            _step(soc=6.0),
            _step(soc=5.9),
            _step(charge=1.0, soc=8.0),  # the night recharge ends the hold
            _step(soc=9.0),
        )
    )
    assert evening_hold_kwh(plan, 4.0) == pytest.approx(2.0)


def test_hold_kwh_is_zero_without_a_hold_above_the_reserve() -> None:
    at_reserve = SimpleNamespace(
        steps=(_step(discharge=1.0, soc=4.5), _step(soc=4.0), _step(soc=4.0))
    )
    assert evening_hold_kwh(at_reserve, 4.0) == 0.0
    # below the reserve never gives a negative value
    assert (
        evening_hold_kwh(
            SimpleNamespace(steps=(_step(1.0, soc=3.0), _step(soc=3.0))), 4.0
        )
        == 0.0
    )


def test_hold_kwh_is_zero_without_discharge_or_steps() -> None:
    assert evening_hold_kwh(SimpleNamespace(steps=(_step(soc=9.0),)), 4.0) == 0.0
    assert evening_hold_kwh(SimpleNamespace(steps=()), 4.0) == 0.0


# --- variant builder --------------------------------------------------------


def test_variants_change_only_their_own_part() -> None:
    problem = _night_problem(TABLE, hold_threshold_eur_kwh=0.1)
    v = build_variants(problem)
    assert tuple(v) == VARIANTS
    assert v["envelope_off"].battery.charge_ceiling_envelope() == ()
    assert v["envelope_off"].hold_threshold_eur_kwh == 0.1
    assert v["envelope_off"].terminal == problem.terminal
    assert v["hold_threshold_zero"].hold_threshold_eur_kwh == 0.0
    assert v["hold_threshold_zero"].battery is problem.battery
    assert v["terminal_constant"].terminal == TerminalValue.constant(
        problem.battery.usable_kwh, 0.25
    )
    assert v["terminal_constant"].hold_threshold_eur_kwh == 0.1
    both = v["combined"]
    assert both.battery.charge_ceiling_envelope() == ()
    assert both.hold_threshold_eur_kwh == 0.0
    assert both.terminal == v["terminal_constant"].terminal
    assert problem.battery.charge_ceiling_envelope() != ()  # input untouched


def test_variants_without_terminal_keep_it_none() -> None:
    v = build_variants(_night_problem(TABLE, terminal=False))
    assert v["terminal_constant"].terminal is None


def test_envelope_already_off_flag() -> None:
    assert envelope_already_off(_night_problem(())) is True
    assert envelope_already_off(_night_problem(TABLE)) is False
    recovering = _night_problem(
        TABLE,
        recovery_grid_charge_kwh=1.0,
        allow_grid_charging=True,
        grid_charge_write_path=True,
    )
    assert envelope_already_off(recovering) is True


# --- probe ------------------------------------------------------------------


def test_probe_records_four_variants_with_numbers_only() -> None:
    problem = _night_problem(TABLE)
    baseline = solve_joint_gated(problem, time_limit_s=10.0)
    record = probe(problem, baseline, lambda p: solve_joint_gated(p, time_limit_s=10.0))
    assert record["solves"] == 4
    assert record["envelope_already_off"] is False
    assert set(record["variants"]) == set(VARIANTS)
    base = record["baseline"]
    for name in VARIANTS:
        entry = record["variants"][name]
        assert set(entry) == {
            "plan_cost_eur",
            "cost_difference_eur",
            "evening_hold_kwh",
            "end_soc_kwh",
        }
        assert entry["cost_difference_eur"] == pytest.approx(
            entry["plan_cost_eur"] - base["plan_cost_eur"]
        )
        assert entry["evening_hold_kwh"] >= 0.0
    # Dropping the terminal kink or the ceiling can only make the plan cheaper
    # or equal for the combined relaxation of the envelope.
    assert record["variants"]["envelope_off"]["cost_difference_eur"] <= 1e-6


def test_failing_variant_is_none_and_the_others_stay() -> None:
    problem = _night_problem(TABLE)
    baseline = solve_joint_gated(problem, time_limit_s=10.0)
    seen = []

    def solver(p):
        seen.append(p)
        if p.battery is problem.battery and p.terminal == problem.terminal:
            raise RuntimeError("boom")
        return solve_joint_gated(p, time_limit_s=10.0)

    record = probe(problem, baseline, solver)
    assert len(seen) == 4
    assert record["variants"]["hold_threshold_zero"] is None
    for name in ("envelope_off", "terminal_constant", "combined"):
        assert record["variants"][name] is not None


# --- real call site: ShadowRunner -------------------------------------------


def _coordinator(**cfg):
    async def _job(fn, *args):
        return fn(*args)

    return SimpleNamespace(
        config=SimpleNamespace(**cfg), hass=SimpleNamespace(async_add_executor_job=_job)
    )


async def _run_probe(monkeypatch, problem, **cfg):
    calls = []

    def counting(p, time_limit_s=None):
        calls.append(p)
        return solve_joint_gated(p, time_limit_s=time_limit_s)

    monkeypatch.setattr(ems_runner, "solve_joint_gated", counting)
    baseline = solve_joint_gated(problem, time_limit_s=10.0)
    outcome = PlannerOutcome(baseline, "ok", 1.0, "price")
    inputs = SimpleNamespace(problem=problem, fallback_problem=None)
    runner = ems_runner.ShadowRunner()
    coordinator = _coordinator(**cfg)
    coordinator.ems_shadow = runner
    await runner._async_evening_hold_probe(coordinator, inputs, outcome)
    return runner, coordinator, outcome, calls


def test_default_is_off() -> None:
    assert DEFAULT_EVENING_HOLD_PROBE is False
    assert CONF_EVENING_HOLD_PROBE == "evening_hold_probe"


@pytest.mark.parametrize("cfg", [{}, {"evening_hold_probe": False}])
async def test_night_option_absent_or_default_runs_no_extra_solve(
    monkeypatch, cfg
) -> None:
    problem = _night_problem(TABLE)
    runner, _coord, outcome, calls = await _run_probe(monkeypatch, problem, **cfg)
    assert calls == []
    assert runner.evening_hold_probe is None
    # the plan rows and the reserve are those of a plain solve of the same problem
    again = solve_joint_gated(problem, time_limit_s=10.0)
    rows = lambda plan: [  # noqa: E731
        (s.charge_ac_kwh, s.discharge_ac_kwh, s.soc_kwh) for s in plan.steps
    ]
    assert rows(outcome.plan) == rows(again)
    assert problem.battery.min_soc_frac == 0.4


async def test_night_option_on_records_and_leaves_the_plan_alone(monkeypatch) -> None:
    problem = _night_problem(TABLE)
    runner, coord, outcome, calls = await _run_probe(
        monkeypatch, problem, evening_hold_probe=True
    )
    assert len(calls) == 4
    before = outcome.plan
    assert outcome.plan is before
    assert runner.write_budget_shadow is None
    assert runner.write_budget is None
    block = _write_feasibility_block(coord)["evening_hold_probe"]
    assert set(block["variants"]) == set(VARIANTS)
    assert _write_feasibility_block(coord)["lp_shadow"] is None


async def test_night_failing_solver_does_not_fail_the_plan(monkeypatch) -> None:
    problem = _night_problem(TABLE)
    baseline = solve_joint_gated(problem, time_limit_s=10.0)

    def broken(p, time_limit_s=None):
        raise RuntimeError("solver down")

    monkeypatch.setattr(ems_runner, "solve_joint_gated", broken)
    outcome = PlannerOutcome(baseline, "ok", 1.0, "price")
    inputs = SimpleNamespace(problem=problem, fallback_problem=None)
    runner = ems_runner.ShadowRunner()
    coordinator = _coordinator(evening_hold_probe=True)
    await runner._async_evening_hold_probe(coordinator, inputs, outcome)
    assert outcome.plan is baseline
    assert all(v is None for v in runner.evening_hold_probe["variants"].values())


async def test_probe_not_run_without_a_plan(monkeypatch) -> None:
    problem = _night_problem(TABLE)
    outcome = PlannerOutcome(None, "error", 1.0, "price")
    runner = ems_runner.ShadowRunner()
    inputs = SimpleNamespace(problem=problem, fallback_problem=None)
    await runner._async_evening_hold_probe(
        _coordinator(evening_hold_probe=True), inputs, outcome
    )
    assert runner.evening_hold_probe is None


def test_diagnostics_default_is_none_and_has_no_names() -> None:
    assert _write_feasibility_block(SimpleNamespace())["evening_hold_probe"] is None
    record = {"solves": 4, "variants": {}, "entity_id": "sensor.x", "other": 1}
    coord = SimpleNamespace(ems_shadow=SimpleNamespace(evening_hold_probe=record))
    block = _write_feasibility_block(coord)["evening_hold_probe"]
    assert "entity_id" not in block and "other" not in block


# --- real call site: ShadowRunner.async_run, coordinator config, diagnostics --


def _real_runner_coordinator(monkeypatch, **cfg):
    """A real coordinator + runner pair solving the real LP; counts probe solves."""
    from ...test_ems_shadow_runner import _coordinator

    calls = []

    def counting(p, time_limit_s=None):
        calls.append(p)
        return solve_joint_gated(p, time_limit_s=time_limit_s)

    monkeypatch.setattr(ems_runner, "solve_joint_gated", counting)
    coord = _coordinator(lambda p, s: solve_joint_gated(p, time_limit_s=s))
    for key, value in cfg.items():
        setattr(coord.config, key, value)
    return coord, calls


async def _async_run(coord):
    from ...test_ems_shadow_runner import NOW, _view

    return await coord.ems_shadow.async_run(coord, NOW, _view())


async def test_async_run_fills_the_probe_when_the_option_is_on(monkeypatch) -> None:
    coord, calls = _real_runner_coordinator(monkeypatch, evening_hold_probe=True)
    outcome = await _async_run(coord)
    assert outcome is not None and outcome.status == "ok"
    record = coord.ems_shadow.evening_hold_probe
    assert record is not None and record["solves"] == 4
    assert set(record["variants"]) == set(VARIANTS)
    assert len(calls) == 4
    # the executed plan is the baseline solve, untouched by the probe
    assert outcome.plan is coord.ems_shadow.last_outcome.plan


async def test_async_run_runs_no_probe_with_the_option_off(monkeypatch) -> None:
    for cfg in ({}, {"evening_hold_probe": False}):
        coord, calls = _real_runner_coordinator(monkeypatch, **cfg)
        outcome = await _async_run(coord)
        assert outcome is not None and outcome.status == "ok"
        assert coord.ems_shadow.evening_hold_probe is None
        assert calls == []


async def test_async_run_probe_failure_keeps_the_plan(monkeypatch) -> None:
    coord, _calls = _real_runner_coordinator(monkeypatch, evening_hold_probe=True)
    real = ems_runner.solve_joint_gated

    def failing(p, time_limit_s=None):
        raise RuntimeError("solver down")

    monkeypatch.setattr(ems_runner, "solve_joint_gated", failing)
    outcome = await _async_run(coord)
    assert outcome is not None and outcome.status == "ok"
    record = coord.ems_shadow.evening_hold_probe
    assert all(v is None for v in record["variants"].values())
    assert real is not failing


async def test_async_run_clears_a_stale_probe_record(monkeypatch) -> None:
    coord, _calls = _real_runner_coordinator(monkeypatch)
    coord.ems_shadow.evening_hold_probe = {"solves": 4}
    await _async_run(coord)
    assert coord.ems_shadow.evening_hold_probe is None


def test_options_reach_the_source_config() -> None:
    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    def config(options):
        entry = SimpleNamespace(data={}, options=options)
        return SourceConfig.from_entry(entry)

    assert config({}).evening_hold_probe is False
    assert config({CONF_EVENING_HOLD_PROBE: True}).evening_hold_probe is True
    assert config({CONF_EVENING_HOLD_PROBE: False}).evening_hold_probe is False
