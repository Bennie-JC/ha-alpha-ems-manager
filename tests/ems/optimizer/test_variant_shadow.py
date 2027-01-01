"""Shadow planner variants (option ``planner_variant_shadow``, default off).

Synthetic data only. Mode: shadow: the variants never change the plan.
"""

from __future__ import annotations

import ast
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    CONF_PLANNER_VARIANT_SHADOW,
    DEFAULT_PLANNER_VARIANT_SHADOW,
)
from custom_components.alpha_ems_manager.diagnostics import _write_feasibility_block
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.insight import variant_shadow
from custom_components.alpha_ems_manager.ems.insight.variant_shadow import (
    MAX_LISTED_QUARTERS,
    VARIANTS,
    VariantContext,
    VariantSkip,
    run_variants,
)
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome
from custom_components.alpha_ems_manager.ems_bridge import solve_joint_gated

from ..lp_scenario_helpers import make_problem

N = 48
CTX = VariantContext(0.01, 0.02, "winter", 1.0)


def _problem():
    bat = BatterySpec(
        capacity_kwh=10.0,
        min_soc_frac=0.2,
        max_soc_frac=1.0,
        max_charge_kw=4.0,
        max_discharge_kw=4.0,
        bands=(EfficiencyBand(4.0, 0.95, 0.95),),
    )
    price = [0.10] * 16 + [0.35] * 16 + [0.20] * 16
    return make_problem(price, [0.04] * N, [0.3] * N, [0.0] * N, bat, 5.0)


def _same(problem, ctx):
    return problem


def _shifted(problem, ctx):
    return replace(problem, import_price=[p * 3 for p in problem.import_price])


def _boom(problem, ctx):
    raise RuntimeError("builder failed")


def _solve(p):
    return solve_joint_gated(p, time_limit_s=10.0)


def test_default_is_off_and_registry_holds_only_margin_variant() -> None:
    assert DEFAULT_PLANNER_VARIANT_SHADOW is False
    assert CONF_PLANNER_VARIANT_SHADOW == "planner_variant_shadow"
    assert list(VARIANTS) == [
        "margin_0_02",
        "season_margin_winter",
        "season_margin_summer",
        "horizon_48h",
        "grid_margin_single_count",
    ]


def test_self_check_variant_records_numbers_and_no_difference() -> None:
    problem = _problem()
    base = _solve(problem)
    record = run_variants(problem, base, CTX, _solve, {"self_check": _same})
    entry = record["variants"]["self_check"]
    assert entry["status"] == "ok"
    assert entry["quarters_differing"] == 0
    assert entry["differing_quarters"] == []
    assert isinstance(entry["solve_s"], float)
    assert abs(entry["euro"]["delta_eur"]) < 1e-6
    assert record["pricing_basis"] == "mean(export_prices)"


def test_changed_variant_lists_differing_quarters_up_to_the_cap() -> None:
    problem = _problem()
    base = _solve(problem)
    entry = run_variants(problem, base, CTX, _solve, {"v": _shifted})["variants"]["v"]
    assert entry["status"] == "ok"
    assert entry["quarters_differing"] >= 0
    assert len(entry["differing_quarters"]) <= MAX_LISTED_QUARTERS
    for row in entry["differing_quarters"]:
        assert len(row) == 3


def test_raising_solve_or_builder_is_an_error_record_and_others_stay() -> None:
    problem = _problem()
    base = _solve(problem)
    calls = []

    def solve(p):
        calls.append(p)
        if len(calls) == 1:
            raise TimeoutError("limit")
        return _solve(p)

    record = run_variants(
        problem, base, CTX, solve, {"a": _same, "b": _same, "c": _boom}
    )["variants"]
    assert record["a"]["status"] == "error" and record["a"]["euro"] is None
    assert record["b"]["status"] == "ok"
    assert record["c"]["status"] == "error"
    assert len(calls) == 2  # the failing builder never reached the solver


def test_skip_is_recorded_without_a_solve() -> None:
    problem = _problem()
    calls = []
    record = run_variants(
        problem,
        _solve(problem),
        CTX,
        lambda p: calls.append(p),
        {"s": lambda p, c: VariantSkip("not applicable")},
    )["variants"]["s"]
    assert record["status"] == "skipped" and record["reason"] == "not applicable"
    assert calls == []


def test_one_solve_per_variant() -> None:
    problem = _problem()
    base = _solve(problem)
    calls = []

    def solve(p):
        calls.append(p)
        return base

    run_variants(problem, base, CTX, solve, {"a": _same, "b": _shifted})
    assert len(calls) == 2


def test_record_is_numbers_only() -> None:
    problem = _problem()
    record = run_variants(problem, _solve(problem), CTX, _solve, {"a": _same})

    def walk(v):
        if isinstance(v, dict):
            for k, x in v.items():
                assert isinstance(k, str)
                walk(x)
        elif isinstance(v, list | tuple):
            for x in v:
                walk(x)
        else:
            assert v is None or isinstance(v, bool | int | float | str)

    walk(record)


# --- import guard (AC-6) -------------------------------------------------------

FORBIDDEN = (
    "backup_reserve",
    "coordinator",
    "execution",
    "dispatch",
    "writer",
    "register",
    "ems_runner",
    "ems_bridge",
)


def test_module_imports_nothing_from_writers_reserve_or_execution() -> None:
    source = Path(variant_shadow.__file__).read_text()
    tree = ast.parse(source)
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = "." * node.level + (node.module or "")
            names.append(base)
            names += [f"{base}.{a.name}" for a in node.names]
    for name in names:
        assert not any(bad in name for bad in FORBIDDEN), name
    for token in ("0x0712", "0x084F", "0x0850", "cutoff"):
        assert token not in source


# --- real call site: ShadowRunner ----------------------------------------------


def _coordinator(**cfg):
    jobs = []

    async def _job(fn, *args):
        jobs.append(threading.current_thread())
        return fn(*args)

    return SimpleNamespace(
        config=SimpleNamespace(**cfg),
        hass=SimpleNamespace(async_add_executor_job=_job),
        jobs=jobs,
    )


async def _run(monkeypatch, problem, *, status="ok", solver=None, **cfg):
    calls = []

    def counting(p, time_limit_s=None):
        calls.append((p, time_limit_s))
        return (solver or solve_joint_gated)(p, time_limit_s=time_limit_s)

    monkeypatch.setattr(ems_runner, "solve_joint_gated", counting)
    monkeypatch.setattr(variant_shadow, "VARIANTS", {"self_check": _same})
    baseline = solve_joint_gated(problem, time_limit_s=10.0)
    outcome = PlannerOutcome(baseline if status == "ok" else None, status, 1.0, "price")
    inputs = SimpleNamespace(problem=problem, fallback_problem=None)
    runner = ems_runner.ShadowRunner()
    coord = _coordinator(**cfg)
    coord.ems_shadow = runner
    await runner._async_planner_variant_shadow(coord, inputs, outcome)
    return runner, coord, outcome, calls


@pytest.mark.parametrize("cfg", [{}, {"planner_variant_shadow": False}])
async def test_option_off_runs_no_solve_and_diagnostics_is_none(
    monkeypatch, cfg
) -> None:
    runner, coord, _o, calls = await _run(monkeypatch, _problem(), **cfg)
    assert calls == []
    assert runner.planner_variant_shadow is None
    assert _write_feasibility_block(coord)["planner_variant_shadow"] is None


async def test_option_on_records_one_solve_with_limit_in_executor(
    monkeypatch,
) -> None:
    runner, coord, outcome, calls = await _run(
        monkeypatch, _problem(), planner_variant_shadow=True
    )
    assert len(calls) == 1 and calls[0][1] == 10.0
    assert coord.jobs  # went through async_add_executor_job
    entry = runner.planner_variant_shadow["variants"]["self_check"]
    assert entry["status"] == "ok" and entry["quarters_differing"] == 0
    block = _write_feasibility_block(coord)["planner_variant_shadow"]
    assert block["variants"]["self_check"]["status"] == "ok"
    assert outcome.plan is not None


async def test_failing_solver_gives_error_and_keeps_the_plan(monkeypatch) -> None:
    problem = _problem()
    baseline = solve_joint_gated(problem, time_limit_s=10.0)
    monkeypatch.setattr(variant_shadow, "VARIANTS", {"self_check": _same})

    def broken(p, time_limit_s=None):
        raise RuntimeError("solver down")

    monkeypatch.setattr(ems_runner, "solve_joint_gated", broken)
    outcome = PlannerOutcome(baseline, "ok", 1.0, "price")
    runner = ems_runner.ShadowRunner()
    await runner._async_planner_variant_shadow(
        _coordinator(planner_variant_shadow=True),
        SimpleNamespace(problem=problem, fallback_problem=None),
        outcome,
    )
    assert outcome.plan is baseline
    assert runner.planner_variant_shadow["variants"]["self_check"]["status"] == "error"


async def test_no_plan_runs_nothing(monkeypatch) -> None:
    runner, _c, _o, calls = await _run(
        monkeypatch, _problem(), status="error", planner_variant_shadow=True
    )
    assert calls == [] and runner.planner_variant_shadow is None


def test_diagnostics_block_drops_unknown_keys() -> None:
    record = {"pricing_basis": "x", "variants": {}, "entity_id": "sensor.x"}
    coord = SimpleNamespace(ems_shadow=SimpleNamespace(planner_variant_shadow=record))
    block = _write_feasibility_block(coord)["planner_variant_shadow"]
    assert set(block) == {"pricing_basis", "variants", "daily"}
    assert block["daily"] == []


# --- real call site: ShadowRunner.async_run -----------------------------------


def _real(monkeypatch, **cfg):
    from ...test_ems_shadow_runner import _coordinator as real_coordinator

    calls = []

    def counting(p, time_limit_s=None):
        calls.append(p)
        return solve_joint_gated(p, time_limit_s=time_limit_s)

    monkeypatch.setattr(ems_runner, "solve_joint_gated", counting)
    monkeypatch.setattr(variant_shadow, "VARIANTS", {"self_check": _same})
    coord = real_coordinator(lambda p, s: solve_joint_gated(p, time_limit_s=s))
    for key, value in cfg.items():
        setattr(coord.config, key, value)
    return coord, calls


async def _async_run(coord):
    from ...test_ems_shadow_runner import NOW, _view

    return await coord.ems_shadow.async_run(coord, NOW, _view())


async def test_async_run_fills_record_and_builds_context(monkeypatch) -> None:
    coord, calls = _real(monkeypatch, planner_variant_shadow=True)
    outcome = await _async_run(coord)
    assert outcome is not None and outcome.status == "ok"
    record = coord.ems_shadow.planner_variant_shadow
    assert record["variants"]["self_check"]["status"] == "ok"
    assert len(calls) == 1
    ctx = coord.ems_shadow.variant_context
    assert isinstance(ctx, VariantContext) and ctx.season_factor == 1.0
    # one local hour per live step, each a valid clock hour
    assert len(ctx.local_hours) > 0
    assert all(0 <= h < 24 for h in ctx.local_hours)
    assert outcome.plan is coord.ems_shadow.last_outcome.plan


async def test_async_run_option_off_and_stale_record_cleared(monkeypatch) -> None:
    coord, calls = _real(monkeypatch)
    coord.ems_shadow.planner_variant_shadow = {"variants": {}}
    await _async_run(coord)
    assert coord.ems_shadow.planner_variant_shadow is None
    assert calls == []


def test_option_reaches_the_source_config() -> None:
    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    def config(options):
        return SourceConfig.from_entry(SimpleNamespace(data={}, options=options))

    assert config({}).planner_variant_shadow is False
    assert config({CONF_PLANNER_VARIANT_SHADOW: True}).planner_variant_shadow is True


# --- variant margin_0_02 (AC-1..AC-3) -------------------------------------------


def _margin_problem(wear=0.0):
    bat = BatterySpec(
        capacity_kwh=10.0,
        min_soc_frac=0.2,
        max_soc_frac=1.0,
        max_charge_kw=4.0,
        max_discharge_kw=4.0,
        bands=(EfficiencyBand(4.0, 0.95, 0.95),),
        wear_eur_per_dc_kwh=wear,
    )
    price = [0.10] * 16 + [0.16] * 16 + [0.12] * 16
    return make_problem(price, [0.04] * N, [0.3] * N, [0.0] * N, bat, 2.0)


def test_margin_variant_registered_with_extras_ac1() -> None:
    problem = _margin_problem()
    usable = problem.battery.usable_kwh
    ctx = VariantContext(1.5, 0.0, "winter", 1.0)
    record = run_variants(problem, _solve(problem), ctx, _solve)["variants"]
    entry = record["margin_0_02"]
    assert entry["status"] == "ok"
    assert entry["min_trade_gain_per_kwh"] == 0.02
    assert entry["min_trade_gain_per_run_eur"] == pytest.approx(0.02 * usable)
    assert entry["live_min_trade_gain_per_run_eur"] == 1.5


def test_margin_variant_hurdle_and_no_mutation_ac2() -> None:
    from custom_components.alpha_ems_manager.ems.optimizer import margins

    problem = _margin_problem(wear=0.01)
    before = replace(problem)
    usable = problem.battery.usable_kwh
    ctx = VariantContext(1.5, 0.03, "winter", 1.0)
    built = VARIANTS["margin_0_02"](problem, ctx)
    expected = margins.effective_hurdle(0.02 * usable, usable, 0.03, 0.01, 0.95)
    assert built.hurdle_eur_kwh == pytest.approx(expected)
    assert built is not problem
    assert problem == before and problem.hurdle_eur_kwh == 0.0


def test_margin_variant_carries_season_scaled_live_margin() -> None:
    from custom_components.alpha_ems_manager.ems.optimizer import margins

    problem = _margin_problem()
    usable = problem.battery.usable_kwh
    ctx = VariantContext(1.5, 0.05, "summer", 0.5)
    built = VARIANTS["margin_0_02"](problem, ctx)
    # live scaled margin 0.025 binds over 0.02 per kWh
    assert built.hurdle_eur_kwh == pytest.approx(0.025)
    assert built.hurdle_eur_kwh == pytest.approx(
        margins.effective_hurdle(0.02 * usable, usable, 0.025, 0.0, 0.95)
    )


def test_margin_variant_binding_margin_and_quarters_ac3() -> None:
    problem = _margin_problem()
    base = _solve(replace(problem, hurdle_eur_kwh=0.0))
    # Live plan without hurdle; variant hurdle 0.05 blocks the thin 0.10 -> 0.16 trade.
    ctx = VariantContext(0.0, 0.05, "winter", 1.0)
    entry = run_variants(problem, base, ctx, _solve)["variants"]["margin_0_02"]
    assert entry["binding_margin"] == "grid_charge_margin"
    assert entry["charge_quarters_lost"] + entry["charge_quarters_gained"] >= 1
    assert entry["charge_quarters_lost"] >= entry["charge_quarters_gained"]
    assert entry["euro"] is not None and "delta_eur" in entry["euro"]
    ctx2 = VariantContext(0.0, 0.0, "winter", 1.0)
    entry2 = run_variants(problem, base, ctx2, _solve)["variants"]["margin_0_02"]
    assert entry2["binding_margin"] == "trade_gain"


def test_margin_variant_equals_live_when_gain_already_002() -> None:
    problem = _margin_problem()
    usable = problem.battery.usable_kwh
    live = replace(problem, hurdle_eur_kwh=0.02)
    ctx = VariantContext(0.02 * usable, 0.0, "winter", 1.0)
    entry = run_variants(live, _solve(live), ctx, _solve)["variants"]["margin_0_02"]
    assert entry["quarters_differing"] == 0
    assert entry["charge_quarters_gained"] == entry["charge_quarters_lost"] == 0


# --- variants season_margin_winter / season_margin_summer ------------------------

_SEASONS = ("winter", "summer")


@pytest.mark.parametrize("live", _SEASONS)
def test_season_variants_both_run_and_state_live_season_ac1(live) -> None:
    problem = _margin_problem()
    ctx = VariantContext(0.0, 0.0, live, 1.0)
    out = run_variants(problem, _solve(problem), ctx, _solve)["variants"]
    for season in _SEASONS:
        entry = out[f"season_margin_{season}"]
        assert entry["status"] == "ok"
        assert entry["season"] == live
        assert entry["is_live_season"] is (season == live)


def test_live_season_comes_from_context_not_clock_ac1() -> None:
    problem = _margin_problem()
    extras = variant_shadow.VARIANT_EXTRAS["season_margin_summer"]
    base = _solve(problem)
    on = extras(problem, VariantContext(season="summer"), base, base)
    off = extras(problem, VariantContext(season="winter"), base, base)
    assert on["is_live_season"] is True and off["is_live_season"] is False
    assert extras(problem, VariantContext(), base, base)["is_live_season"] is False


@pytest.mark.parametrize("season", _SEASONS)
def test_season_hurdle_has_scaled_live_margin_plus_table_ac2(season) -> None:
    problem = _margin_problem(wear=0.01)
    usable = problem.battery.usable_kwh
    ctx = VariantContext(1.5, 0.05, "summer", 0.5)
    built = VARIANTS[f"season_margin_{season}"](problem, ctx)
    table = variant_shadow.SHADOW_SEASON_MARGIN_EUR_PER_KWH[season]
    from custom_components.alpha_ems_manager.ems.optimizer import margins

    expected = margins.effective_hurdle(1.5, usable, 0.05 * 0.5 + table, 0.01, 0.95)
    assert built.hurdle_eur_kwh == pytest.approx(expected)
    assert built is not problem and problem.hurdle_eur_kwh == 0.0


def test_live_season_factors_untouched_ac2() -> None:
    from custom_components.alpha_ems_manager.ems.optimizer import params

    assert params.SEASON_MARGIN_FACTOR == {"winter": 1.0, "summer": 1.0}
    assert set(variant_shadow.SHADOW_SEASON_MARGIN_EUR_PER_KWH) == set(_SEASONS)


def test_season_record_shows_binding_margin_and_noop_ac3() -> None:
    problem = _margin_problem()
    base = _solve(replace(problem, hurdle_eur_kwh=0.0))
    # No live margin and trade gain 1.5: the small additive margin does not bind.
    ctx = VariantContext(1.5, 0.0, "winter", 1.0)
    out = run_variants(problem, base, ctx, _solve)["variants"]
    assert out["season_margin_summer"]["binding_margin"] == "trade_gain"
    # A larger live margin binds.
    ctx2 = VariantContext(0.0, 0.2, "winter", 1.0)
    out2 = run_variants(problem, base, ctx2, _solve)["variants"]
    assert out2["season_margin_winter"]["binding_margin"] == "grid_charge_margin"
    assert out2["season_margin_winter"]["applied_margin_eur_per_kwh"] == pytest.approx(
        0.2 + variant_shadow.SHADOW_SEASON_MARGIN_EUR_PER_KWH["winter"]
    )


# --- daily roll-up (#4847) -----------------------------------------------------

from datetime import date, datetime  # noqa: E402

from custom_components.alpha_ems_manager.ems.insight.variant_shadow import (  # noqa: E402
    MAX_DAILY_DAYS,
    roll_up,
)


def _rec(status="ok", euro=0.5, q=2, s=1.0, basis="flat"):
    return {
        "pricing_basis": basis,
        "variants": {
            "v": {"status": status, "euro": euro, "quarters_differing": q, "solve_s": s}
        },
    }


def test_roll_up_sums_per_variant_and_splits_days_ac1() -> None:
    d1, d2 = date(2026, 12, 28), date(2026, 12, 29)
    state = roll_up({}, _rec(euro=0.5, q=2, s=1.0), d1)
    state = roll_up(state, _rec(euro=0.25, q=3, s=3.0), d1)
    state = roll_up(state, _rec(status="error", euro=None, q=None, s=0.5), d1)
    state = roll_up(state, _rec(status="skipped", euro=None, q=0, s=0.0), d1)
    state = roll_up(state, _rec(euro=1.0, q=1, s=2.0), d2)
    assert list(state) == ["2026-12-28", "2026-12-29"]
    a = state["2026-12-28"]["variants"]["v"]
    assert a == {
        "runs": 4,
        "euro_sum": 0.75,
        "euro_missing_runs": 2,
        "quarters_differing": 5,
        "failures": 1,
        "skipped": 1,
        "solve_s_total": 4.5,
        "solve_s_max": 3.0,
        "euro_last": 0.25,
        "night_charge_kwh_ac_live_last": None,
        "night_charge_kwh_ac_variant_last": None,
    }
    b = state["2026-12-29"]["variants"]["v"]
    assert b["runs"] == 1 and b["euro_sum"] == 1.0 and b["solve_s_max"] == 2.0
    assert state["2026-12-28"]["pricing_basis"] == "flat"


def test_roll_up_last_figures_keep_latest_value_ac1_ac2_ac3() -> None:
    def rec(euro, live=None, var=None):
        r = _rec(euro=euro)
        r["variants"]["v"]["night_charge_kwh_ac_live"] = live
        r["variants"]["v"]["night_charge_kwh_ac_variant"] = var
        return r

    first = roll_up({}, rec(None), "d1")["d1"]["variants"]["v"]
    assert first["euro_last"] is None
    assert first["night_charge_kwh_ac_live_last"] is None
    state = roll_up({}, rec(0.5, 1.0, 2.0), "d1")
    state = roll_up(state, rec(0.25, 1.5, "x"), "d1")
    a = state["d1"]["variants"]["v"]
    assert (a["euro_last"], a["euro_sum"]) == (0.25, 0.75)
    assert a["night_charge_kwh_ac_live_last"] == 1.5
    assert a["night_charge_kwh_ac_variant_last"] == 2.0  # non-numeric ignored
    state = roll_up(state, rec(None), "d1")  # no figures: earlier values stay
    a = state["d1"]["variants"]["v"]
    assert a["euro_last"] == 0.25 and a["night_charge_kwh_ac_live_last"] == 1.5
    state = roll_up(state, rec(0.1, 3.0, 4.0), "d2")
    b = state["d2"]["variants"]["v"]
    assert (b["euro_last"], b["night_charge_kwh_ac_live_last"]) == (0.1, 3.0)
    assert state["d1"]["variants"]["v"]["euro_last"] == 0.25


def test_roll_up_is_pure() -> None:
    state = roll_up({}, _rec(), date(2026, 12, 28))
    snapshot = repr(state)
    roll_up(state, _rec(), date(2026, 12, 28))
    assert repr(state) == snapshot  # input untouched


def test_roll_up_missing_euro_not_added_ac2() -> None:
    horizon = _rec(euro=None, q=4)
    horizon["variants"]["v"]["euro_basis"] = "not_comparable_different_horizon"
    state = roll_up(roll_up({}, horizon, "d"), _rec(euro=0.2), "d")
    acc = state["d"]["variants"]["v"]
    assert acc["euro_sum"] == 0.2 and acc["euro_missing_runs"] == 1
    # an error record carrying a stray euro is still not summed
    stray = roll_up({}, _rec(status="error", euro=9.0), "d")["d"]["variants"]["v"]
    assert stray["euro_sum"] == 0.0 and stray["euro_missing_runs"] == 1
    assert stray["failures"] == 1


def test_roll_up_bounded_to_14_days_ac3() -> None:
    state: dict = {}
    for i in range(20):
        state = roll_up(state, _rec(), date(2026, 12, 1 + i))
    assert len(state) == MAX_DAILY_DAYS == 14
    assert next(iter(state)) == "2026-12-07" and list(state)[-1] == "2026-12-20"


def test_roll_up_ignores_record_without_variants() -> None:
    assert roll_up({}, None, "d") == {}
    assert roll_up({}, {"variants": {}}, "d") == {}


async def test_runner_rolls_up_only_with_option_on_ac3(monkeypatch) -> None:
    runner, coord, _o, _c = await _run(
        monkeypatch, _problem(), planner_variant_shadow=True
    )
    day = next(iter(runner.planner_variant_daily))
    assert runner.planner_variant_daily[day]["variants"]["self_check"]["runs"] == 1
    await runner._async_planner_variant_shadow(
        coord, SimpleNamespace(problem=_problem(), fallback_problem=None), _o
    )
    assert runner.planner_variant_daily[day]["variants"]["self_check"]["runs"] == 2
    coord.config.planner_variant_shadow = False
    await runner._async_planner_variant_shadow(
        coord, SimpleNamespace(problem=_problem(), fallback_problem=None), _o
    )
    assert runner.planner_variant_daily == {}
    runner2, _coord2, _o2, _c2 = await _run(monkeypatch, _problem())
    assert runner2.planner_variant_daily == {}


async def test_runner_day_boundary_uses_local_day_ac1(monkeypatch) -> None:
    runner, coord, outcome, _c = await _run(
        monkeypatch, _problem(), planner_variant_shadow=True
    )
    runner.planner_variant_daily = {}
    inputs = SimpleNamespace(problem=_problem(), fallback_problem=None)
    tz = ems_runner.dt_util.DEFAULT_TIME_ZONE
    for hour in (23, 0):
        when = datetime(2026, 12, 28 + (hour == 0), hour, 30, tzinfo=tz)
        await runner._async_planner_variant_shadow(coord, inputs, outcome, when)
    assert list(runner.planner_variant_daily) == ["2026-12-28", "2026-12-29"]


async def test_diagnostics_daily_ordered_and_json_ac4(monkeypatch) -> None:
    import json

    runner, coord, _o, _c = await _run(
        monkeypatch, _problem(), planner_variant_shadow=True
    )
    runner.planner_variant_daily = roll_up(
        roll_up({}, _rec(), "2026-12-29"), _rec(), "2026-12-28"
    )
    block = _write_feasibility_block(coord)["planner_variant_shadow"]
    assert [d["day"] for d in block["daily"]] == ["2026-12-28", "2026-12-29"]
    assert block["daily"][0]["pricing_basis"] == "flat"
    assert block["daily"][0]["variants"]["v"]["euro_sum"] == 0.5
    json.dumps(block)


# --- grid_margin_single_count (night-charge figures) -------------------------


def _hours(n=N, start=20):
    """Local hour per step, one step per hour, crossing midnight."""
    return tuple((start + i) % 24 for i in range(n))


def test_single_count_record_fields_and_live_plan_untouched() -> None:
    problem = _margin_problem()
    before = replace(problem)
    base = _solve(problem)
    rows = [(s.charge_ac_kwh, s.discharge_ac_kwh, s.soc_kwh) for s in base.steps]
    ctx = VariantContext(0.0, 0.0, "winter", 1.0, local_hours=_hours(problem.steps))
    entry = run_variants(problem, base, ctx, _solve)["variants"][
        "grid_margin_single_count"
    ]
    assert entry["status"] == "ok"
    for key in (
        "euro",
        "quarters_differing",
        "night_charge_kwh_ac_live",
        "night_charge_kwh_ac_variant",
    ):
        assert key in entry
    assert problem == before and problem.grid_margin_single_count is False
    assert rows == [
        (s.charge_ac_kwh, s.discharge_ac_kwh, s.soc_kwh) for s in base.steps
    ]


def test_single_count_empty_local_hours_gives_null_figures() -> None:
    problem = _margin_problem()
    entry = run_variants(problem, _solve(problem), CTX, _solve)["variants"][
        "grid_margin_single_count"
    ]
    assert entry["status"] == "ok"
    assert entry["night_charge_kwh_ac_live"] is None
    assert entry["night_charge_kwh_ac_variant"] is None


def test_single_count_skipped_when_already_on() -> None:
    problem = replace(_margin_problem(), grid_margin_single_count=True)
    entry = run_variants(problem, _solve(problem), CTX, _solve)["variants"][
        "grid_margin_single_count"
    ]
    assert entry["status"] == "skipped"
    assert entry["reason"] == "already_on"


def test_single_count_night_figures_count_only_night_hours() -> None:
    steps = [SimpleNamespace(charge_ac_kwh=1.0) for _ in range(10)]
    plan = SimpleNamespace(steps=steps)
    # hours 21,22,23,0,...,6,7,8 -> window edges: 22 in, 21 out, 6 in, 7 out
    hours = (21, 22, 23, 0, 5, 6, 7, 8, 12, 3)
    assert variant_shadow._night_charge_kwh_ac(plan, hours) == 6.0
    # a hour tuple shorter than the plan only counts the covered steps
    assert variant_shadow._night_charge_kwh_ac(plan, (22, 23)) == 2.0
    ctx = VariantContext(local_hours=hours)
    out = variant_shadow._single_count_extras(None, ctx, plan, plan)
    assert out == {
        "night_charge_kwh_ac_live": 6.0,
        "night_charge_kwh_ac_variant": 6.0,
    }
