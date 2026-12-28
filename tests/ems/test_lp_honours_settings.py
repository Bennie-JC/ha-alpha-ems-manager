"""The LP honours the grid-charge switch, the effective hurdle and the wear cost."""

from __future__ import annotations

import ast
import math
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_bridge as bridge
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.execution.translate import (
    GRID_CHARGING_DISABLED,
    plan_to_quarter_rows,
)
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    build_and_solve,
    effective_hurdle,
    solve_plan,
)
from custom_components.alpha_ems_manager.ems.optimizer.margins import (
    wear_dc_from_ac_option,
)
from custom_components.alpha_ems_manager.ems.optimizer.result import StepPlan
from custom_components.alpha_ems_manager.ems.reserve_model import rounded_cutoff_percent
from custom_components.alpha_ems_manager.ems.tariffs.model import TariffRules
from custom_components.alpha_ems_manager.ems_runtime import missed as missed_mod

ETA = 0.9


def _bat(wear: float = 0.0) -> BatterySpec:
    return BatterySpec(
        capacity_kwh=10.0,
        min_soc_frac=0.0,
        max_soc_frac=1.0,
        bands=(EfficiencyBand(5.0, ETA, ETA),),
        wear_eur_per_dc_kwh=wear,
    )


def _problem(**kw) -> Problem:
    base = {
        "steps": 4,
        "step_h": 1.0,
        # cheap night, PV in step 1, expensive evening load
        "import_price": [0.05, 0.05, 0.40, 0.40],
        "export_price": [0.0] * 4,
        "load_kwh": [0.0, 0.0, 2.0, 2.0],
        "pv_kwh": [0.0, 1.0, 0.0, 0.0],
        "battery": _bat(),
        "inverter": InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        "soc0_kwh": 0.0,
    }
    base.update(kw)
    return Problem(**base)


def test_wear_helper_is_pinned_with_round_numbers() -> None:
    assert wear_dc_from_ac_option(0.01, 0.9, 0.9) == pytest.approx(
        0.01 * (0.9 + 1 / 0.9)
    )
    assert wear_dc_from_ac_option(0.01, 0.9, 0.9) == pytest.approx(0.0201111, abs=1e-7)
    assert wear_dc_from_ac_option(0.0, 0.9, 0.9) == 0.0
    assert wear_dc_from_ac_option(0.01, 1.0, 1.0) == pytest.approx(0.02)
    with pytest.raises(ValueError, match="efficiencies"):
        wear_dc_from_ac_option(0.01, 0.0, 0.9)


def test_lp_wear_on_a_round_trip_equals_legacy() -> None:
    option = 0.01
    wear = wear_dc_from_ac_option(option, ETA, ETA)
    sol = build_and_solve(_problem(battery=_bat(wear)))
    charge, discharge = sol.charge_ac_kwh.sum(), sol.discharge_ac_kwh.sum()
    assert charge > 1.0 and sol.soc_kwh[-1] == pytest.approx(0.0, abs=1e-6)
    assert sol.term_values["wear"] == pytest.approx(
        option * (charge + discharge), abs=1e-6
    )


def test_grid_charging_off_charges_only_from_pv() -> None:
    on = build_and_solve(_problem(allow_grid_charging=True))
    off = build_and_solve(_problem(allow_grid_charging=False))
    assert on.import_kwh[:2].sum() > 1.0
    assert off.import_kwh[:2].sum() == pytest.approx(0.0, abs=1e-6)
    assert off.charge_ac_kwh.sum() > 0.5
    assert (off.charge_ac_kwh <= off.pv_used_kwh + 1e-6).all()


def test_grid_charging_off_holds_without_a_hurdle_and_with_zero_pv() -> None:
    off = build_and_solve(
        _problem(allow_grid_charging=False, pv_kwh=[0.0] * 4, hurdle_eur_kwh=0.0)
    )
    assert off.charge_ac_kwh.sum() == pytest.approx(0.0, abs=1e-6)


def test_hurdle_above_the_spread_blocks_grid_charging_below_allows_it() -> None:
    # gain per charged AC kWh is about 0.9*0.9*0.40 - 0.05 = 0.274
    pv0 = [0.0] * 4
    high = build_and_solve(_problem(pv_kwh=pv0, hurdle_eur_kwh=0.30))
    low = build_and_solve(_problem(pv_kwh=pv0, hurdle_eur_kwh=0.20))
    assert high.charge_ac_kwh.sum() == pytest.approx(0.0, abs=1e-6)
    assert low.charge_ac_kwh.sum() > 1.0


def _no_pv_export(**kw) -> Problem:
    """No PV: the only export source is the battery, so wear alone can block it."""
    base = {
        "pv_kwh": [0.0] * 4,
        "load_kwh": [0.0] * 4,
        "import_price": [0.05, 0.05, 0.60, 0.60],
        "export_price": [0.0, 0.0, 0.0, 0.50],
        "soc0_kwh": 5.0,
    }
    base.update(kw)
    return _problem(**base)


def _exported(plan) -> float:
    return sum(s.export_kwh for s in plan.steps)


_T0 = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)


def test_export_when_the_margin_clears_wear() -> None:
    plan = solve_plan(_no_pv_export(battery=_bat(0.0)))
    assert _exported(plan) > 1.0
    exporting = [s for s in plan.steps if s.export_kwh > 1e-6]
    assert all(s.discharge_ac_kwh > 1e-6 for s in exporting)
    rows = plan_to_quarter_rows(plan, _T0, smooth_battery_states=False)
    export_rows = [r for r in rows if r.action == "export"]
    assert export_rows and all(r.not_executable is None for r in export_rows)


def test_no_export_when_wear_exceeds_the_export_margin() -> None:
    # the export margin is at most 0.50 per AC kWh; a wear of 1.0 per DC kWh dwarfs it
    plan = solve_plan(_no_pv_export(battery=_bat(1.0)))
    assert _exported(plan) == pytest.approx(0.0, abs=1e-6)
    assert not [r for r in plan_to_quarter_rows(plan, _T0) if r.action == "export"]


def test_no_export_at_negative_export_price() -> None:
    plan = solve_plan(_no_pv_export(export_price=[-0.10] * 4, battery=_bat(0.0)))
    assert all(s.export_kwh == pytest.approx(0.0, abs=1e-6) for s in plan.steps)
    assert not [r for r in plan_to_quarter_rows(plan, _T0) if r.action == "export"]


def _row_plan(*steps: StepPlan):
    return SimpleNamespace(steps=steps, simultaneous_steps=())


def _step(i, imp, charge) -> StepPlan:
    return StepPlan(i, imp, 0.0, charge, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0)


def test_translation_refuses_only_grid_charge_rows_when_switch_is_off() -> None:
    plan = _row_plan(_step(0, 1.0, 1.0), _step(1, 0.0, 1.0), _step(2, 0.0, 0.0))
    now = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
    off = plan_to_quarter_rows(plan, now, allow_grid_charging=False)
    assert off[0].not_executable == GRID_CHARGING_DISABLED
    assert off[1].not_executable is None and off[1].action == "charge"
    assert off[2].not_executable is None or off[2].action == "hold"
    on = plan_to_quarter_rows(plan, now)
    assert on[0].not_executable is None


def _snap(**kw) -> bridge.BridgeSnapshot:
    t0 = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
    fc = ForecastSeries(t0, t0, 15, (0.2,) * 400, (0.2,) * 400, (0.2,) * 400)
    base = {
        "now": t0 + timedelta(hours=10, minutes=7),
        "soc_kwh": 5.0,
        "battery_capacity_kwh": 10.0,
        "battery_min_soc_percent": 10.0,
        "battery_max_charge_kw": 5.0,
        "battery_max_discharge_kw": 5.0,
        "battery_round_trip_efficiency_percent": 81.0,
        "market_prices": (0.1,) * 400,
        "prices_start": t0,
        "load_forecast": fc,
        "pv_forecast": fc,
        "tariff": TariffRules(
            energy_tax=0.1, purchase_margin=0.015, export_adjustment=0.0182
        ),
    }
    base.update(kw)
    return bridge.BridgeSnapshot(**base)


def test_bridge_passes_the_effective_hurdle_wear_and_switch() -> None:
    snap = _snap(
        allow_grid_charging=False,
        minimum_trade_gain_eur=0.9,
        grid_charge_margin_eur_per_kwh=0.02,
        wear_options={"battery_throughput_cost_eur_per_kwh": 0.5},
    )
    problem = bridge.build_problem_inputs(snap).inputs.problem
    # The stored value is a floor: 0.5 AC is above the derived default once converted.
    wear = wear_dc_from_ac_option(0.5, ETA, ETA)
    assert wear > 0.11
    assert problem.battery.wear_eur_per_dc_kwh == pytest.approx(wear)
    usable = 10.0 * (bridge.BATTERY_MAX_SOC_PERCENT / 100.0 - 0.1)
    assert problem.hurdle_eur_kwh == pytest.approx(
        effective_hurdle(0.9, usable, 0.02, wear, math.sqrt(0.81))
    )
    assert problem.allow_grid_charging is False


def test_bridge_defaults_add_no_hurdle_and_the_derived_default_wear() -> None:
    problem = bridge.build_problem_inputs(_snap()).inputs.problem
    assert problem.hurdle_eur_kwh == 0.0
    # #3117: wear is derived on the usable capacity (10 kWh nominal, 8.9 kWh
    # usable with the 10 % floor planned as its rounded write floor of 11 %),
    # not the nominal one: 9750 EUR net / (10000 cycles x 8.9 kWh).
    assert problem.battery.wear_eur_per_dc_kwh == pytest.approx(
        9750 / (10000 * 8.9) * (365 / (10000 / 15))  # unknown estimate: prior
    )
    assert problem.allow_grid_charging is True


def test_snapshot_reads_the_legacy_settings_from_the_config() -> None:
    config = SimpleNamespace(
        allow_grid_charging=False,
        minimum_trade_gain_eur=0.5,
        grid_charge_margin_eur_per_kwh=0.03,
    )
    options = {"battery_throughput_cost_eur_per_kwh": 0.02}
    coord = SimpleNamespace(
        config=config, entry=SimpleNamespace(data={}, options=options)
    )
    snap = bridge.snapshot_from_coordinator(coord, datetime(2027, 1, 5, tzinfo=UTC))
    assert snap.allow_grid_charging is False
    assert snap.minimum_trade_gain_eur == 0.5
    assert snap.grid_charge_margin_eur_per_kwh == 0.03
    assert snap.wear_options == options
    # No config at all: the legacy default (off) applies.
    bare = bridge.snapshot_from_coordinator(
        SimpleNamespace(entry=SimpleNamespace(data={}, options={})),
        datetime(2027, 1, 5, tzinfo=UTC),
    )
    assert bare.allow_grid_charging is False


def test_missed_value_uses_the_same_wear_helper() -> None:
    src = ast.parse(Path(missed_mod.__file__).read_text())
    names = {n.id for n in ast.walk(src) if isinstance(n, ast.Name)}
    assert "wear_for_battery" in names


def test_live_snapshot_carries_the_settings_into_the_lp() -> None:
    from custom_components.alpha_ems_manager import ems_runner
    from tests.test_ems_shadow_runner import CONFIG_FIELDS, NOW, _view

    cfg = SimpleNamespace(
        **{
            **CONFIG_FIELDS,
            "allow_grid_charging": False,
            "minimum_trade_gain_eur": 0.5,
            "grid_charge_margin_eur_per_kwh": 0.03,
        }
    )
    options = {"battery_throughput_cost_eur_per_kwh": 0.02}
    coordinator = SimpleNamespace(
        config=cfg, entry=SimpleNamespace(data={}, options=options)
    )
    snap = ems_runner.snapshot_from_refresh(coordinator, NOW, _view())
    assert snap.allow_grid_charging is False
    assert snap.minimum_trade_gain_eur == 0.5
    assert snap.grid_charge_margin_eur_per_kwh == 0.03
    assert snap.wear_options == options


def test_solver_respects_max_export_kw() -> None:
    t0 = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
    pv = ForecastSeries(t0, t0, 15, (1.5,) * 400, (1.5,) * 400, (1.5,) * 400)
    load = ForecastSeries(t0, t0, 15, (0.0,) * 400, (0.0,) * 400, (0.0,) * 400)

    def plan(**kw):
        snap = _snap(
            soc_kwh=9.0,
            market_prices=(0.30,) * 400,
            load_forecast=load,
            pv_forecast=pv,
            tariff=TariffRules(
                energy_tax=0.0, purchase_margin=0.015, export_adjustment=0.0182
            ),
            **kw,
        )
        return solve_plan(bridge.build_problem_inputs(snap).inputs.problem)

    free = plan()
    capped = plan(max_export_kw=1.0)
    assert max(s.export_kwh for s in free.steps) > 0.25 + 1e-6
    assert all(s.export_kwh <= 0.25 + 1e-6 for s in capped.steps)
    assert _exported(capped) > 0.0


def test_snapshot_reads_max_export_kw_and_defaults_to_none() -> None:
    def snap_for(**cfg):
        coord = SimpleNamespace(
            config=SimpleNamespace(**cfg), entry=SimpleNamespace(data={}, options={})
        )
        return bridge.snapshot_from_coordinator(coord, datetime(2027, 1, 5, tzinfo=UTC))

    assert snap_for(max_export_kw=2.5).max_export_kw == 2.5
    assert snap_for().max_export_kw is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(-1, None), (0, 0.0), ("abc", None), (None, None), ("2.5", 2.5)],
)
def test_negative_max_export_kw_reads_as_none(raw, expected) -> None:
    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    entry = SimpleNamespace(data={}, options={"max_export_kw": raw})
    assert SourceConfig.from_entry(entry).max_export_kw == expected


def test_live_snapshot_carries_the_export_and_ac_limits() -> None:
    from custom_components.alpha_ems_manager import ems_runner
    from tests.test_ems_shadow_runner import CONFIG_FIELDS, NOW, _view

    cfg = SimpleNamespace(**{**CONFIG_FIELDS, "max_export_kw": 3.0})
    coord = SimpleNamespace(config=cfg, inverter_max_ac_kw=6.0)
    snap = ems_runner.snapshot_from_refresh(coord, NOW, _view())
    assert snap.max_export_kw == 3.0
    assert snap.inverter_max_ac_kw == 6.0
    bare = ems_runner.snapshot_from_refresh(
        SimpleNamespace(config=SimpleNamespace(**CONFIG_FIELDS)), NOW, _view()
    )
    assert bare.max_export_kw is None and bare.inverter_max_ac_kw is None


def test_solver_never_plans_pv_plus_discharge_above_the_ac_limit() -> None:
    t0 = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
    pv = ForecastSeries(t0, t0, 15, (3.25,) * 400, (3.25,) * 400, (3.25,) * 400)
    load = ForecastSeries(t0, t0, 15, (0.0,) * 400, (0.0,) * 400, (0.0,) * 400)
    snap = _snap(
        soc_kwh=9.0,
        battery_max_charge_kw=20.0,
        battery_max_discharge_kw=20.0,
        market_prices=(0.30,) * 400,
        load_forecast=load,
        pv_forecast=pv,
        inverter_max_ac_kw=None,  # no helper: the bridge falls back to 10 kW
        tariff=TariffRules(
            energy_tax=0.0, purchase_margin=0.015, export_adjustment=0.0182
        ),
    )
    plan = solve_plan(bridge.build_problem_inputs(snap).inputs.problem)
    # the model's AC row is pv_used + discharge - spill <= limit (excess spills)
    through = [s.pv_used_kwh + s.discharge_ac_kwh - s.spill_kwh for s in plan.steps]
    assert max(through) <= 2.5 + 1e-6
    assert max(through) > 2.0  # the 10 kW limit is what binds, not an empty plan


# --- configured minimum SoC (restored from the deleted DP-era coverage) -------


def _floor_bat(min_soc_frac: float, capacity: float = 10.0) -> BatterySpec:
    return BatterySpec(
        capacity_kwh=capacity,
        min_soc_frac=min_soc_frac,
        max_soc_frac=1.0,
        bands=(EfficiencyBand(5.0, ETA, ETA),),
    )


def _drain(min_soc_frac: float, capacity: float = 10.0):
    """No PV, a long expensive evening: the plan wants to empty the pack."""
    return solve_plan(
        _problem(
            pv_kwh=[0.0] * 4,
            load_kwh=[0.0, 3.0, 3.0, 3.0],
            import_price=[0.30] * 4,
            battery=_floor_bat(min_soc_frac, capacity),
            soc0_kwh=capacity * 0.8,
        )
    )


def _lowest_soc_frac(plan, capacity: float = 10.0) -> float:
    return min(s.soc_kwh for s in plan.steps) / capacity


def test_a_five_percent_minimum_lets_the_plan_go_below_twenty() -> None:
    # old: test_the_plan_actually_spends_below_the_old_floor_when_it_is_lowered
    twenty = _lowest_soc_frac(_drain(0.20))
    five = _lowest_soc_frac(_drain(0.05))
    assert twenty == pytest.approx(0.20, abs=1e-6)
    assert five < 0.20 - 1e-6, "a 5 % floor must permit going below 20 %"
    assert five >= 0.05 - 1e-9, "and never below the configured 5 %"
    assert five == pytest.approx(0.05, abs=1e-6)


def test_a_zero_minimum_may_empty_the_pack_but_not_go_negative() -> None:
    zero = _lowest_soc_frac(_drain(0.0))
    assert zero == pytest.approx(0.0, abs=1e-6)
    assert zero >= -1e-9


@pytest.mark.parametrize("min_percent", [100.0, 120.0])
def test_a_floor_at_or_above_the_ceiling_gives_no_battery_action(
    min_percent: float,
) -> None:
    # old: test_a_floor_at_the_ceiling_is_the_one_case_with_no_lattice
    # The ceiling is BATTERY_MAX_SOC_PERCENT; use it and one above it.
    floor = max(min_percent, bridge.BATTERY_MAX_SOC_PERCENT)
    result = bridge.build_problem_inputs(_snap(battery_min_soc_percent=floor))
    # No plan to solve and no exception: an invalid-config result, not infeasible.
    assert result.inputs is None
    assert result.reason == bridge.INVALID_CONFIG
    with pytest.raises(ValueError, match="min_soc_frac"):
        BatterySpec(
            capacity_kwh=10.0, min_soc_frac=floor / 100.0, max_soc_frac=floor / 100.0
        )


def test_a_floor_just_below_the_ceiling_still_solves() -> None:
    floor = bridge.BATTERY_MAX_SOC_PERCENT - 1.0
    result = bridge.build_problem_inputs(_snap(battery_min_soc_percent=floor))
    # The rounded write floor would reach the ceiling: the floor stays as it is.
    assert result.inputs is not None
    assert result.inputs.problem.battery.min_soc_frac == pytest.approx(floor / 100.0)
    plan = solve_plan(result.inputs.problem)
    lo = 10.0 * floor / 100.0
    # The measured start (5.0 kWh) is below this floor: the plan recovers to it
    # and holds it, rather than assuming energy that is not in the battery.
    assert result.inputs.problem.soc0_kwh == pytest.approx(5.0)
    first = next(i for i, s in enumerate(plan.steps) if s.soc_kwh >= lo - 1e-6)
    assert all(s.soc_kwh >= lo - 1e-6 for s in plan.steps[first:])


def test_twenty_percent_is_a_default_and_not_a_rule() -> None:
    # old: test_twenty_percent_is_a_default_and_not_a_rule
    for value in (0.0, 7.5, 10.0, 20.0, 33.3, 60.0):
        problem = bridge.build_problem_inputs(
            _snap(battery_min_soc_percent=value)
        ).inputs.problem
        # The LP plans against the rounded write floor (#3627).
        assert problem.battery.min_soc_frac == pytest.approx(
            rounded_cutoff_percent(value) / 100.0
        )


def test_a_non_round_pack_gets_a_proportional_floor() -> None:
    # old: test_a_non_round_pack_gets_a_proportional_floor_too
    snap = _snap(battery_capacity_kwh=13.7, battery_min_soc_percent=12.0, soc_kwh=10.0)
    problem = bridge.build_problem_inputs(snap).inputs.problem
    # 12 % is planned as its rounded write floor, 13 % (#3627).
    assert problem.battery.capacity_kwh * problem.battery.min_soc_frac == pytest.approx(
        1.781
    )
    plan = _drain(0.13, capacity=13.7)
    assert min(s.soc_kwh for s in plan.steps) == pytest.approx(1.781, abs=1e-6)
    assert _lowest_soc_frac(plan, 13.7) == pytest.approx(0.13, abs=1e-6)


def test_pv_only_charge_flag_blocks_grid_charge_in_flagged_steps() -> None:
    free = build_and_solve(_problem())
    flagged = build_and_solve(_problem(pv_only_charge=[True] * 4))
    assert free.import_kwh[:2].sum() > 1.0
    assert flagged.import_kwh[:2].sum() == pytest.approx(0.0, abs=1e-6)
    assert (flagged.charge_ac_kwh <= flagged.pv_used_kwh + 1e-6).all()


def test_pv_only_charge_applies_per_step() -> None:
    sol = build_and_solve(_problem(pv_only_charge=[True, False, False, False]))
    # Step 0 is flagged (no PV there, so no charge); step 1 may use the grid.
    assert sol.charge_ac_kwh[0] == pytest.approx(0.0, abs=1e-6)
    assert sol.import_kwh[1] > 1.0


def test_pv_only_charge_wrong_length_raises() -> None:
    with pytest.raises(ValueError, match="pv_only_charge"):
        build_and_solve(_problem(pv_only_charge=[True]))
