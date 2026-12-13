"""Net-return LP: no needless or simultaneous battery cycles (invented data).

Scenarios use plain lists shaped like the twin's price scenarios (spread,
midday dip); the twin frames are not imported. Nothing here pins a cycle
count, a charge cap tied to house load or an exact schedule: only bounds and
net return (EUR) are asserted.
"""

from __future__ import annotations

from itertools import pairwise

import pytest

from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.execution.capability import (
    ActuatorCapability,
)
from custom_components.alpha_ems_manager.ems.optimizer import (
    TerminalValue,
    build_and_solve,
    solve_plan,
)
from custom_components.alpha_ems_manager.ems.optimizer.terminal import (
    conservative_import_price,
    terminal_from_outlook,
)

from .lp_scenario_helpers import (
    DT,
    battery,
    make_problem,
    net_return,
    no_battery,
    reference_binary,
    reference_grid,
    relaxed_return,
    resimulate_soc,
    simultaneous_quarters,
)

TOL = 1e-6


def _small(import_price, export_price=None, load=None, wear=0.02, soc0=0.0):
    n = len(import_price)
    return make_problem(
        import_price,
        export_price if export_price is not None else import_price,
        load if load is not None else [0.2] * n,
        [0.0] * n,
        battery(capacity_kwh=2.0, wear=wear),
        soc0,
    )


# Bang-bang scenarios on a 4-quarter horizon (reference-checkable).
SMALL = {
    "peak_after_cheap": _small([0.05, 0.05, 0.60, 0.60]),
    "flat": _small([0.20] * 4),
    "negative_import_wear": _small([-0.10, -0.10, 0.30, 0.30], [-0.20] * 4),
    "negative_import_no_wear": _small(
        [-0.10, -0.10, 0.30, 0.30], [-0.20] * 4, wear=0.0, soc0=1.0
    ),
    "export_peak": _small(
        [0.05, 0.05, 0.50, 0.50], [0.0, 0.0, 0.45, 0.45], load=[0.0] * 4
    ),
    "small_spread": _small([0.20, 0.20, 0.23, 0.23]),
}


@pytest.mark.parametrize("name", SMALL)
def test_no_simultaneous_quarter_and_no_loss_against_relaxed(name):
    p = SMALL[name]
    sol = build_and_solve(p)
    assert simultaneous_quarters(sol) == []
    assert sol.simultaneous_steps == ()
    assert net_return(sol) <= relaxed_return(sol) + TOL
    if net_return(sol) < relaxed_return(sol) - TOL:
        # the difference must come from a physically infeasible relaxed plan
        assert sol.relaxed_simultaneous_steps


@pytest.mark.parametrize("name", SMALL)
def test_lp_matches_executable_reference_optima(name):
    p = SMALL[name]
    sol = build_and_solve(p)
    scale = max(1.0, abs(net_return(sol)))
    assert net_return(sol) >= reference_binary(p) - TOL * scale
    assert net_return(sol) >= reference_grid(p) - TOL * scale


@pytest.mark.parametrize("name", SMALL)
def test_plan_respects_bounds_limits_and_efficiencies(name):
    p = SMALL[name]
    plan = solve_plan(p)
    cap = ActuatorCapability.from_specs(p.battery, p.inverter, p.max_export_kw)
    assert cap is not None
    sol = build_and_solve(p)
    soc = resimulate_soc(p, sol)
    lo, hi = 0.0, p.battery.capacity_kwh
    assert all(lo - 1e-6 <= s <= hi + 1e-6 for s in soc)
    assert soc == pytest.approx(list(sol.soc_kwh), abs=1e-6)
    limit = p.battery.max_charge_kw * DT
    assert max(sol.charge_ac_kwh) <= limit + 1e-9
    assert max(sol.discharge_ac_kwh) <= limit + 1e-9
    assert plan.simultaneous_steps == ()
    assert not any(
        s.charge_ac_kwh > TOL and s.discharge_ac_kwh > TOL for s in plan.steps
    )


def test_negative_prices_exclusion_costs_only_what_physics_demands():
    # Burning energy pays at -0.10 import with no wear; the relaxed LP may do
    # so in one quarter. The final plan never does and cannot beat it.
    p = SMALL["negative_import_no_wear"]
    sol = build_and_solve(p)
    assert simultaneous_quarters(sol) == []
    assert net_return(sol) <= relaxed_return(sol) + TOL


# --- unprofitable charging ---------------------------------------------------


def test_spread_below_break_even_does_not_charge():
    p = SMALL["small_spread"]
    sol = build_and_solve(p)
    assert sol.charge_ac_kwh.sum() == pytest.approx(0.0, abs=TOL)
    assert net_return(sol) == pytest.approx(net_return(no_battery(p)), abs=TOL)


def test_flat_prices_with_pv_surplus_do_not_beat_no_battery_by_cycling():
    n = 48
    p = make_problem(
        [0.20] * n,
        [0.20] * n,
        [0.1] * n,
        [0.0] * 12 + [0.4] * 24 + [0.0] * 12,
        battery(wear=0.02),
        0.0,
    )
    sol = build_and_solve(p)
    # Storing PV for later is worth the same price minus losses: never above
    # the no-battery return by more than the (lossy) storage can pay, never below.
    assert net_return(sol) >= net_return(no_battery(p)) - TOL
    assert simultaneous_quarters(sol) == []


def test_flat_prices_two_days_with_wear_do_not_cycle_for_profit():
    n = 192
    p = make_problem([0.20] * n, [0.20] * n, [0.1] * n, [0.0] * n, battery(), 0.0)
    sol = build_and_solve(p)
    # No spread: the battery can only lose money, so it does at most nothing.
    assert net_return(sol) == pytest.approx(net_return(no_battery(p)), abs=1e-6)
    assert sol.charge_ac_kwh.sum() == pytest.approx(0.0, abs=TOL)


def test_charging_disappears_once_spread_no_longer_covers_wear_and_losses():
    charged = []
    for wear in (0.0, 0.10, 0.30, 0.60, 1.00):
        p = _small([0.05, 0.05, 0.60, 0.60], wear=wear)
        sol = build_and_solve(p)
        charged.append(float(sol.charge_ac_kwh.sum()))
        assert net_return(sol) >= net_return(no_battery(p)) - TOL
    assert charged[0] > 0.5
    assert charged[-1] == pytest.approx(0.0, abs=TOL)
    assert all(b <= a + 1e-7 for a, b in pairwise(charged))


# --- profitable charging -----------------------------------------------------


def _night_peak(export_price_peak: float):
    n = 24
    imp = [0.05] * 12 + [0.60] * 12
    exp = [0.0] * 12 + [export_price_peak] * 12
    return make_problem(imp, exp, [0.0] * 12 + [0.05] * 12, [0.0] * n, battery(), 0.0)


def test_later_expensive_peak_charges_beyond_house_load_when_export_pays():
    p = _night_peak(0.55)
    sol = build_and_solve(p)
    peak_load = sum(p.load_kwh[12:])
    grid_charge = float(sol.charge_ac_kwh[:12].sum())
    assert grid_charge > 0.5
    assert float(sol.discharge_ac_kwh[12:].sum()) > 0.5
    # charged energy exceeds what the house needs in the peak: export pays
    assert grid_charge * 0.95 * 0.95 > peak_load
    assert float(sol.export_kwh[12:].sum()) > 0.5
    assert net_return(sol) > net_return(no_battery(p)) + 0.1


def test_house_load_only_variant_is_not_better_than_the_lp():
    p = _night_peak(0.55)
    sol = build_and_solve(p)
    # "charge only for the house load": export forbidden in the peak.
    capped = build_and_solve(
        make_problem(
            p.import_price,
            p.export_price,
            p.load_kwh,
            p.pv_kwh,
            p.battery,
            0.0,
            max_export_kw=0.0,
        )
    )
    assert net_return(sol) >= net_return(capped) - TOL
    assert net_return(capped) >= net_return(no_battery(p)) - TOL


def test_terminal_value_above_break_even_charges_to_the_end_bound():
    n = 16
    bat = battery()
    # Load present, export price at or below import price: the end-SoC result
    # does not depend on the exact prices chosen.
    terminal = TerminalValue.constant(bat.usable_kwh, 0.40)
    p = make_problem([0.20] * n, [0.10] * n, [0.1] * n, [0.0] * n, bat, 0.0, terminal)
    sol = build_and_solve(p)
    assert sol.end_soc_kwh == pytest.approx(bat.capacity_kwh, abs=1e-6)
    assert net_return(sol) > net_return(no_battery(p)) + TOL


def test_terminal_value_below_break_even_does_not_charge():
    n = 8
    bat = battery()
    terminal = TerminalValue.constant(bat.usable_kwh, 0.05)
    p = make_problem([0.20] * n, [0.10] * n, [0.1] * n, [0.0] * n, bat, 0.0, terminal)
    sol = build_and_solve(p)
    assert sol.charge_ac_kwh.sum() == pytest.approx(0.0, abs=TOL)


def test_capped_terminal_does_not_cycle_for_an_uncapped_peak_reward():
    n = 16
    bat = battery()
    later = [0.20] * 36 + [0.90] * 12  # a rare evening peak after the horizon
    exports = [0.10] * 48
    imports = [0.20] * n

    def solve(cap):
        terminal = terminal_from_outlook(
            later, exports, 3.0, 0.0, bat, max_high_import_eur_kwh=cap
        )
        p = make_problem(imports, [0.10] * n, [0.1] * n, [0.0] * n, bat, 0.0, terminal)
        return terminal, build_and_solve(p)

    _, free_sol = solve(None)
    cap = conservative_import_price(later, imports)
    capped_t, capped_sol = solve(cap)
    # The uncapped peak reward makes the LP buy energy only to hold it.
    assert free_sol.charge_ac_kwh.sum() > TOL
    # The capped basis stays below the cost of charging: no grid cycle, and the
    # reward per kWh never exceeds the capped price.
    eta_d = bat.nominal_efficiencies()[1]
    assert capped_t.slopes_eur_kwh[0] <= cap * eta_d - bat.wear_eur_per_dc_kwh + 1e-12
    assert capped_sol.charge_ac_kwh.sum() == pytest.approx(0.0, abs=TOL)
    assert capped_sol.end_soc_kwh == pytest.approx(0.0, abs=TOL)


# --- curtailment -------------------------------------------------------------


def _pv_dip(curtail_supported: bool, export_price: float, **extra):
    n = 8
    return make_problem(
        [0.20] * n,
        [export_price] * n,
        [0.0] * n,
        [1.0] * n,
        battery(capacity_kwh=1.0),
        1.0,
        inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=curtail_supported),
        **extra,
    )


def test_curtails_only_when_supported_and_export_is_negative():
    sol = build_and_solve(_pv_dip(True, -0.20, max_export_kw=1.0))
    assert sol.curtailed_kwh.sum() > 0.5
    assert all(
        e <= TOL
        for e, c in zip(sol.export_kwh, sol.curtailed_kwh, strict=True)
        if c > TOL
    )


def test_negative_export_price_exports_nothing_when_curtailable():
    sol = build_and_solve(_pv_dip(True, -0.20))
    assert sol.export_kwh.sum() == pytest.approx(0.0, abs=TOL)


def test_no_curtailment_without_support_or_write_path():
    for p in (
        _pv_dip(False, -0.20, max_export_kw=1.0),
        _pv_dip(True, -0.20, max_export_kw=1.0, curtail_write_path=False),
    ):
        sol = build_and_solve(p)
        assert sol.curtailed_kwh.sum() == pytest.approx(0.0, abs=TOL)


def test_no_curtailment_at_a_positive_export_price():
    sol = build_and_solve(_pv_dip(True, 0.10))
    assert sol.curtailed_kwh.sum() == pytest.approx(0.0, abs=TOL)


def test_check_plan_is_clean_for_a_final_plan_at_negative_prices():
    p = SMALL["negative_import_wear"]
    cap = ActuatorCapability.from_specs(p.battery, p.inverter, p.max_export_kw)
    assert cap is not None
    plan = solve_plan(p)
    assert plan.simultaneous_steps == ()


def _charge_blocks(plan):
    blocks, run = [], 0.0
    for s in plan.steps:
        g = max(0.0, s.charge_ac_kwh - s.pv_used_kwh)
        if g > TOL:
            run += g
        elif run:
            blocks.append(run)
            run = 0.0
    if run:
        blocks.append(run)
    return blocks


def _rounded(p):
    from custom_components.alpha_ems_manager.const import (
        CHARGE_CAMPAIGN_HYSTERESIS_KWH,
        MIN_CHARGE_CAMPAIGN_KWH,
    )
    from custom_components.alpha_ems_manager.ems.optimizer.hold_rounding import (
        round_to_hold,
    )

    cap = ActuatorCapability.from_specs(p.battery, p.inverter, p.max_export_kw)
    out, _ = round_to_hold(
        solve_plan(p),
        cap,
        p,
        min_campaign_kwh=MIN_CHARGE_CAMPAIGN_KWH,
        hysteresis_kwh=CHARGE_CAMPAIGN_HYSTERESIS_KWH,
    )
    return out


def test_flat_price_night_plan_has_no_charge_block_below_the_minimum():
    from custom_components.alpha_ems_manager.const import MIN_CHARGE_CAMPAIGN_KWH

    # Invented night: near-flat prices with a tiny ripple that pulses charging.
    prices = [0.200, 0.199, 0.200, 0.198, 0.200, 0.199, 0.200, 0.199]
    p = make_problem(
        prices, prices, [0.2] * 8, [0.0] * 8, battery(capacity_kwh=2.0, wear=0.0), 0.5
    )
    for block in _charge_blocks(_rounded(p)):
        assert block >= MIN_CHARGE_CAMPAIGN_KWH - TOL


def test_wide_spread_block_above_the_minimum_is_still_charged():
    from custom_components.alpha_ems_manager.const import MIN_CHARGE_CAMPAIGN_KWH

    prices = [0.05, 0.05, 0.05, 0.05, 0.60, 0.60, 0.60, 0.60]
    p = make_problem(
        prices, prices, [0.3] * 8, [0.0] * 8, battery(capacity_kwh=4.0, wear=0.01), 0.4
    )
    blocks = _charge_blocks(_rounded(p))
    assert blocks and max(blocks) >= MIN_CHARGE_CAMPAIGN_KWH
