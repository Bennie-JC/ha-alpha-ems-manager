"""Joint exclusivity: grid charge, EV and boiler never share a quarter (#4426)."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

pytest.importorskip("highspy")

from custom_components.alpha_ems_manager.ems.assets import BoilerBufferLoad, EvCharger
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan
from custom_components.alpha_ems_manager.ems.optimizer.model import (
    ComfortRequirement,
    build_and_solve,
    exclusive_steps,
)
from custom_components.alpha_ems_manager.ems_bridge import (
    JointProblemBuilder,
    shadow_joint_problem,
)

DT = 0.25
N = 48
DEPART = 32
TOL = 1e-6
BAT = BatterySpec(
    capacity_kwh=10.0,
    min_soc_frac=0.1,
    max_soc_frac=0.9,
    bands=(EfficiencyBand(5.0, 0.95, 0.95),),
    wear_eur_per_dc_kwh=0.0,
)
INV = InverterSpec(max_ac_kw=8.0, curtail_supported=False)


def _ev(**kw) -> EvCharger:
    base = {
        "steps": N,
        "plugged_in": True,
        "departure_step": DEPART,
        "required_kwh": 16.0,
        "power_min_kw": 1.4,
        "power_max_kw": 7.0,
        "min_kwh": 0.0,
        "soft_target_kwh": 16.0,
        "shortfall_cost_eur_per_kwh": 2.0,
    }
    base.update(kw)
    return EvCharger(**base)


def _boiler(**kw) -> BoilerBufferLoad:
    base = {
        "steps": N,
        "step_hours": DT,
        "power_max_kw": 2.0,
        "volume_l": 200.0,
        "t_min_c": 45.0,
        "t_max_c": 65.0,
        "start_temp_c": 46.0,
        "loss_per_step": 0.002,
        "t_amb_c": (15.0,) * N,
        "draw_kwh_th": tuple(0.4 if t in (6, 14, 22) else 0.0 for t in range(N)),
        "name": "boiler",
    }
    base.update(kw)
    return BoilerBufferLoad(**base)


def _flat_night(loads, price=0.10, **kw) -> Problem:
    """Flat cheap night until departure, expensive afterwards: a grid charge pays."""
    prices = [price if t < DEPART else 0.40 for t in range(N)]
    base = {
        "steps": N,
        "step_h": DT,
        "import_price": prices,
        "export_price": [0.0] * N,
        "load_kwh": [0.1] * N,
        "pv_kwh": [0.0] * N,
        "battery": BAT,
        "inverter": INV,
        "soc0_kwh": 1.5,
        "loads": tuple(loads),
    }
    base.update(kw)
    return Problem(**base)


def _flags(plan, problem):
    grid = np.array([s.grid_charge_kwh > 1e-5 for s in plan.steps])
    ev = np.array(plan.loads["ev"]) > 1e-5
    boiler = np.array(plan.loads.get("boiler", [0.0] * problem.steps)) > 1e-5
    return grid, ev, boiler


def _overlaps(plan, problem, steps=None):
    grid, ev, boiler = _flags(plan, problem)
    count = grid.astype(int) + ev.astype(int) + boiler.astype(int)
    return [t for t in range(problem.steps) if count[t] >= 2]


def _loads():
    return [_ev(), _boiler()]


def test_without_the_field_the_three_overlap() -> None:
    # Guards the tests below: the flat night really makes them share quarters.
    problem = _flat_night(_loads())
    assert _overlaps(solve_plan(problem), problem)


def test_positive_all_in_price_bans_any_two_of_the_three() -> None:
    problem = _flat_night(_loads(), all_in_import_price=[0.10] * N)
    plan = solve_plan(problem)
    assert plan.status == "Optimal"
    assert _overlaps(plan, problem) == []
    _grid, ev, boiler = _flags(plan, problem)
    assert ev.any() and boiler.any()  # the rule does not just switch loads off


def test_bare_negative_price_with_positive_all_in_keeps_the_ban() -> None:
    prices = [-0.05 if t < DEPART else 0.40 for t in range(N)]
    problem = _flat_night(
        _loads(),
        import_price=prices,
        export_price=[-0.10] * N,
        all_in_import_price=[0.10] * N,
    )
    plan = solve_plan(problem)
    assert _overlaps(plan, problem) == []
    assert len(exclusive_steps(problem)) == DEPART


def test_negative_all_in_price_is_not_banned_here() -> None:
    problem = _flat_night(_loads(), all_in_import_price=[-0.01] * N)
    assert exclusive_steps(problem) == ()


def test_relax_mask_lifts_single_steps() -> None:
    relax = [t == 3 for t in range(N)]
    problem = _flat_night(
        _loads(), all_in_import_price=[0.1] * N, exclusive_relax_steps=relax
    )
    assert 3 not in exclusive_steps(problem)
    assert len(exclusive_steps(problem)) == DEPART - 1


def test_feasible_need_is_met_before_departure() -> None:
    problem = _flat_night(_loads(), all_in_import_price=[0.10] * N)
    plan = solve_plan(problem)
    ev = problem.loads[0]
    kw = np.array(plan.loads["ev"])
    assert kw[:DEPART].sum() * DT * ev.efficiency >= 16.0 - 1e-4
    assert np.all(np.abs(kw[DEPART:]) <= TOL)
    assert plan.comfort_slack_kwh.get("ev", 0.0) <= 1e-6


def test_infeasible_need_keeps_the_shortfall_and_still_plans() -> None:
    # 40 kWh cannot be delivered by 08:00 at 7 kW (56 kWh max, but the boiler's
    # legionella cycle also needs quarters): the EV falls short, the plan exists.
    problem = _flat_night(
        [_ev(required_kwh=40.0, soft_target_kwh=40.0), _boiler()],
        all_in_import_price=[0.10] * N,
    )
    plain = _flat_night(
        [_ev(required_kwh=40.0, soft_target_kwh=40.0), _boiler()],
    )
    plan, base = solve_plan(problem), solve_plan(plain)
    assert plan.status == "Optimal"
    assert _overlaps(plan, problem) == []
    assert np.array(plan.loads["ev"])[:DEPART].sum() > 0
    assert plan.comfort_slack_kwh.get("ev", 0.0) == pytest.approx(
        base.comfort_slack_kwh.get("ev", 0.0), abs=1e-6
    )


def _tight_boiler() -> BoilerBufferLoad:
    # Hard legionella target at step 8 needs boiler quarters inside the EV window.
    return _boiler(
        legionella_min_c=60.0,
        legionella_by_step=8,
        start_temp_c=50.0,
    )


def test_relaxation_step_one_drops_the_ev_hard_minimum_first() -> None:
    # EV hard minimum fills every quarter before step 8; the boiler hard
    # legionella target needs quarters there too: exclusive is infeasible.
    ev = _ev(departure_step=8, required_kwh=14.0, min_kwh=14.0, soft_target_kwh=14.0)
    problem = _flat_night([ev, _tight_boiler()], all_in_import_price=[0.1] * N)
    raw = build_and_solve(problem)
    assert raw.exclusivity_relaxed == "ev_need"
    assert raw.exclusive_steps  # still exclusive after the first relaxation
    # the legionella floor was never relaxed
    boiler = problem.loads[1]
    temp = raw.load_values["boiler"][N + 8]  # boiler_temp_8
    assert temp >= boiler.legionella_min_c - 1e-6
    # the EV delivered less than its former minimum
    delivered = raw.load_kw["ev"].sum() * DT
    assert delivered < 14.0 - 1e-3


def test_relaxation_step_two_lifts_the_rule_when_ev_need_is_not_enough() -> None:
    # A hard comfort row on the EV cannot be dropped by step one: the rule goes.
    ev = _ev(departure_step=8, required_kwh=14.0, soft_target_kwh=14.0)
    problem = _flat_night(
        [ev, _tight_boiler()],
        all_in_import_price=[0.1] * N,
        comfort=(ComfortRequirement("ev", 8, hard_min_kwh=14.0),),
    )
    raw = build_and_solve(problem)
    assert raw.exclusivity_relaxed == "lifted"
    assert raw.exclusive_steps == ()
    assert raw.load_values["boiler"][N + 8] >= 60.0 - 1e-6


def test_reserve_floor_is_never_relaxed() -> None:
    ev = _ev(departure_step=8, required_kwh=14.0, min_kwh=14.0, soft_target_kwh=14.0)
    problem = _flat_night([ev, _tight_boiler()], all_in_import_price=[0.1] * N)
    raw = build_and_solve(problem)
    floor = BAT.capacity_kwh * BAT.min_soc_frac
    assert raw.soc_kwh.min() >= floor - 1e-6


def test_import_limit_holds_every_quarter() -> None:
    problem = _flat_night(_loads(), all_in_import_price=[0.10] * N, max_import_kw=9.0)
    plan = solve_plan(problem)
    assert max(s.import_kwh for s in plan.steps) <= 9.0 * DT + 1e-6
    assert _overlaps(plan, problem) == []


def test_without_an_ev_load_the_plan_is_identical() -> None:
    loads = [_boiler()]
    plain = solve_plan(_flat_night(loads))
    with_field = solve_plan(_flat_night(loads, all_in_import_price=[0.1] * N))
    assert exclusive_steps(_flat_night(loads, all_in_import_price=[0.1] * N)) == ()
    assert [s.import_kwh for s in with_field.steps] == [
        s.import_kwh for s in plain.steps
    ]
    assert with_field.loads == plain.loads


def test_default_leaves_the_battery_rows_and_reserve_unchanged() -> None:
    # Default (field absent) is the plain LP, also with an EV load present.
    problem = _flat_night(_loads())
    assert problem.all_in_import_price is None
    assert exclusive_steps(problem) == ()
    raw = build_and_solve(problem)
    assert raw.exclusivity_relaxed == "" and raw.exclusive_steps == ()
    plan_a = solve_plan(problem)
    plan_b = solve_plan(replace(problem, exclusive_relax_steps=None))
    assert [s.grid_charge_kwh for s in plan_a.steps] == [
        s.grid_charge_kwh for s in plan_b.steps
    ]
    assert [s.soc_kwh for s in plan_a.steps] == [s.soc_kwh for s in plan_b.steps]


def test_length_mismatch_is_rejected() -> None:
    with pytest.raises(ValueError, match="all_in_import_price"):
        solve_plan(_flat_night(_loads(), all_in_import_price=[0.1] * (N - 1)))


def test_builder_with_all_in_prices_sets_the_field_only_with_an_ev() -> None:
    base = _flat_night([_boiler()])
    prices = [0.12] * N
    with_ev = JointProblemBuilder(base).add_ev(_ev()).with_all_in_prices(prices).build()
    assert tuple(with_ev.all_in_import_price) == tuple(prices)
    no_ev = JointProblemBuilder(base).with_all_in_prices(prices).add_ev(None).build()
    assert no_ev.all_in_import_price is None
    via_shadow = shadow_joint_problem(base, _ev(), None, None, None, prices)
    assert tuple(via_shadow.all_in_import_price) == tuple(prices)
    assert shadow_joint_problem(base, _ev()).all_in_import_price is None


# --- negative all-in price exception (#4428) --------------------------------
#
# Prices come from the real tariff helpers (``AllInPriceService``), never typed
# in by hand. Layout of the 48 quarters: a high-price lead (0-7) in which the
# battery can discharge to make room, a negative-market window (8-11), a cheap
# stretch to the departure and a high tail. The battery starts full, so charging
# in the window needs a discharge first and that discharge carries the wear.

from datetime import date, datetime, timedelta  # noqa: E402
from zoneinfo import ZoneInfo  # noqa: E402

from custom_components.alpha_ems_manager.ems.tariffs.all_in import (  # noqa: E402
    AllInPriceService,
)
from custom_components.alpha_ems_manager.ems.tariffs.from_options import (  # noqa: E402
    TariffOptions,
)
from custom_components.alpha_ems_manager.ems.tariffs.rules import (  # noqa: E402
    netting_active_at,
)

TZ = ZoneInfo("Europe/Amsterdam")
OPTIONS = TariffOptions(rules_from=date(2027, 1, 1), energy_tax_eur_kwh=0.10)
WINDOW = range(8, 12)
MAX_IMPORT_KW = 14.0
# Bare market -0.12 gives an all-in price of about -0.006 (VAT, markup, tax).
SMALL_NEGATIVE = -0.12
CLEAR_NEGATIVE = -0.30


def _starts(day: date) -> list[datetime]:
    base = datetime(day.year, day.month, day.day, tzinfo=TZ)
    return [base + timedelta(minutes=15 * t) for t in range(N)]


def _market(window: float) -> list[float]:
    return [
        0.20 if t < 8 else window if t < 12 else 0.0 if t < DEPART else 0.20
        for t in range(N)
    ]


def _all_in(market, day: date = date(2027, 1, 15)):
    return AllInPriceService.prices(market, _starts(day), OPTIONS, TZ)


def _scenario(window: float, wear: float, *, loads=None, pv=0.0, **kw) -> Problem:
    market = _market(window)
    imp, _exp = _all_in(market)
    base = {
        "import_price": imp,
        "export_price": [-0.6] * N,
        "all_in_import_price": imp,
        "battery": replace(BAT, wear_eur_per_dc_kwh=wear),
        "max_import_kw": MAX_IMPORT_KW,
        "soc0_kwh": 9.0,
        "load_kwh": [1.0 if t < 8 else 0.1 for t in range(N)],
        "pv_kwh": [pv if t in WINDOW else 0.0 for t in range(N)],
    }
    base.update(kw)
    loads = loads or [_ev(required_kwh=6.0, soft_target_kwh=6.0), _boiler()]
    return _flat_night(loads, **base)


def _banned(problem: Problem) -> Problem:
    """The same problem with the ban on every quarter (the separate plan)."""
    return replace(
        problem,
        all_in_import_price=[max(float(p), 0.0) for p in problem.all_in_import_price],
    )


def _device_kw(plan, problem, t: int) -> float:
    """Summed device power plus household load of one quarter, kW."""
    kw = plan.steps[t].grid_charge_kwh / DT + problem.load_kwh[t] / DT
    return kw + sum(plan.loads[name][t] for name in plan.loads)


def _assert_within_limit(plan, problem, limit: float = MAX_IMPORT_KW) -> None:
    for t in range(problem.steps):
        assert _device_kw(plan, problem, t) <= limit + 1e-4, t


def test_scenario_prices_come_from_the_tariff_helpers() -> None:
    problem = _scenario(CLEAR_NEGATIVE, 0.05)
    assert problem.all_in_import_price[8] < 0.0
    assert problem.all_in_import_price[0] > 0.0
    assert exclusive_steps(problem)  # the ban applies outside the window
    assert not set(exclusive_steps(problem)) & set(WINDOW)


def test_case_a_pv_surplus_negative_all_in_allows_simultaneity_within_14kw() -> None:
    # Summer: PV surplus in the window and a clearly negative all-in price.
    problem = _scenario(CLEAR_NEGATIVE, 0.05, pv=4.0)
    plan = solve_plan(problem)
    assert plan.status == "Optimal"
    overlaps = _overlaps(plan, problem)
    assert overlaps and set(overlaps) <= set(WINDOW)
    assert plan.objective_eur < solve_plan(_banned(problem)).objective_eur - 1e-6
    _assert_within_limit(plan, problem)


def test_case_b_negative_all_in_at_night_without_pv_within_14kw() -> None:
    problem = _scenario(CLEAR_NEGATIVE, 0.05, pv=0.0)
    plan = solve_plan(problem)
    overlaps = _overlaps(plan, problem)
    assert overlaps and set(overlaps) <= set(WINDOW)
    assert plan.objective_eur < solve_plan(_banned(problem)).objective_eur - 1e-6
    _assert_within_limit(plan, problem)
    raw = build_and_solve(problem)
    assert set(raw.exception_steps_used) == set(overlaps)


def test_case_d_small_negative_price_does_not_cover_losses_and_wear() -> None:
    # The only way to charge in the window is to discharge first (battery full);
    # that discharge costs wear above what the high-price lead pays.
    # EV only: the boiler alone could profit from a tiny negative price.
    problem = _scenario(
        SMALL_NEGATIVE, 0.40, loads=[_ev(required_kwh=6.0, soft_target_kwh=6.0)]
    )
    assert -0.02 < problem.all_in_import_price[8] < 0.0
    plan = solve_plan(problem)
    assert _overlaps(plan, problem) == []
    assert plan.objective_eur == pytest.approx(
        solve_plan(_banned(problem)).objective_eur, abs=1e-6
    )
    assert build_and_solve(problem).exception_steps_used == ()


def test_case_e_bare_negative_with_positive_all_in_keeps_the_ban() -> None:
    problem = _scenario(-0.05, 0.0)
    assert problem.all_in_import_price[8] > 0.0  # -0.05 bare is positive all-in
    plan = solve_plan(problem)
    assert _overlaps(plan, problem) == []
    assert len(exclusive_steps(problem)) == DEPART
    assert build_and_solve(problem).exception_steps_used == ()


def test_case_f_clearly_negative_only_when_cheaper_incl_losses_and_wear() -> None:
    problem = _scenario(CLEAR_NEGATIVE, 0.05)
    plan = solve_plan(problem)
    raw = build_and_solve(problem)
    assert _overlaps(plan, problem)
    assert raw.exception_steps_used
    # strictly cheaper than the separate plan, which already carries the same
    # charge losses and wear
    assert raw.objective < build_and_solve(_banned(problem)).objective - 1e-6
    _assert_within_limit(plan, problem)


def test_exception_is_reverted_when_it_is_not_cheaper(monkeypatch) -> None:
    # Post-check: a together plan that is not cheaper than the separate one is
    # replaced by the separate plan.
    from custom_components.alpha_ems_manager.ems.optimizer import model

    problem = _scenario(CLEAR_NEGATIVE, 0.05)
    real = model._solve_exclusive

    def fake(p, **kw):
        raw = real(p, **kw)
        banned = all(float(x) >= 0.0 for x in p.all_in_import_price)
        return raw if banned else replace(raw, objective=raw.objective + 100.0)

    monkeypatch.setattr(model, "_solve_exclusive", fake)
    raw = build_and_solve(problem)
    assert raw.exception_steps_used == ()
    assert model._simultaneous_exception_steps(problem, raw) == ()


def test_ev_stop_time_still_applies_in_the_exception() -> None:
    # The EV spec's allowed steps (departure) bound the EV also in the window.
    problem = _scenario(CLEAR_NEGATIVE, 0.05, loads=[_ev(departure_step=10), _boiler()])
    plan = solve_plan(problem)
    assert np.all(np.abs(np.array(plan.loads["ev"])[10:]) <= TOL)


def test_import_limit_binds_the_device_sum_with_pv() -> None:
    # With PV the net import is low, so only the explicit row keeps the gross
    # device sum within the limit.
    problem = _scenario(CLEAR_NEGATIVE, 0.0, pv=6.0, max_import_kw=9.0)
    plan = solve_plan(problem)
    assert _overlaps(plan, problem)
    _assert_within_limit(plan, problem, 9.0)


def test_phase_rows_hold_in_the_exception() -> None:
    problem = _scenario(CLEAR_NEGATIVE, 0.05, phase_limit_kw=(8.0, 8.0, 8.0))
    plan = solve_plan(problem)
    for t in WINDOW:
        phase_kw = sum(plan.loads[name][t] for name in plan.loads)
        assert phase_kw + problem.load_kwh[t] / DT <= 8.0 + 1e-4


def test_no_limit_means_no_extra_row() -> None:
    problem = _scenario(CLEAR_NEGATIVE, 0.05, max_import_kw=None)
    assert solve_plan(problem).status == "Optimal"


# --- regime (netting_2026 versus post_netting_2027) --------------------------


@pytest.mark.parametrize(
    ("day", "netting"),
    [(date(2026, 12, 15), True), (date(2027, 1, 15), False)],
)
def test_regime_is_read_from_netting_active_at(day: date, netting: bool) -> None:
    assert netting_active_at(day) is netting
    imp, exp = _all_in(_market(CLEAR_NEGATIVE), day)
    # the regime shows in the export side: netting credits the import price
    assert (exp[8] == pytest.approx(imp[8])) is netting
    assert imp[8] < 0.0


def test_same_market_price_gives_different_all_in_before_and_after_2027() -> None:
    before = _all_in(_market(CLEAR_NEGATIVE), date(2026, 12, 15))
    after = _all_in(_market(CLEAR_NEGATIVE), date(2027, 1, 15))
    assert before != after
    assert before[0][8] == pytest.approx(after[0][8])
    assert before[1][8] != pytest.approx(after[1][8])


@pytest.mark.parametrize("day", [date(2026, 12, 15), date(2027, 1, 15)])
def test_the_exception_rule_follows_the_all_in_price_of_either_regime(day) -> None:
    imp, _exp = _all_in(_market(CLEAR_NEGATIVE), day)
    problem = replace(
        _scenario(CLEAR_NEGATIVE, 0.05), import_price=imp, all_in_import_price=imp
    )
    assert not set(exclusive_steps(problem)) & set(WINDOW)
    assert _overlaps(solve_plan(problem), problem)


# --- mutation tests: the pins above must go red without wear / all-in ---------


def test_mutation_without_the_wear_term_case_d_turns_red() -> None:
    problem = _scenario(  # wear term removed
        SMALL_NEGATIVE, 0.0, loads=[_ev(required_kwh=6.0, soft_target_kwh=6.0)]
    )
    plan = solve_plan(problem)
    assert _overlaps(plan, problem)  # case d would now see an overlap
    assert plan.objective_eur < solve_plan(_banned(problem)).objective_eur - 1e-6


def test_mutation_bare_price_instead_of_all_in_case_e_turns_red() -> None:
    problem = _scenario(-0.05, 0.0)
    bare = _market(-0.05)
    mutated = replace(problem, all_in_import_price=bare)  # bare swapped in
    plan = solve_plan(mutated)
    assert _overlaps(plan, mutated)  # case e would now see an overlap
    assert _overlaps(solve_plan(problem), problem) == []


def test_exception_steps_and_utc_helper() -> None:
    from custom_components.alpha_ems_manager.ems.optimizer.model import (
        exception_steps,
    )

    problem = _scenario(CLEAR_NEGATIVE, 0.05)
    assert exception_steps(problem) == tuple(WINDOW)
    assert exception_steps(replace(problem, all_in_import_price=None)) == ()


# --- night regression fixture (#4432) -----------------------------------------
#
# Synthetic night, invented round numbers only: flat all-in import 0.20 EUR/kWh
# from 22:00 to 06:00 and 0.30 afterwards, a car needing 10 kWh by 07:00, a boiler
# heating from 47 C to 54 C, an 8 kWh grid-charge need and the default 02:30 stop.
# The horizon starts at 22:00 NL, so step 18 is 02:30 and step 36 is 07:00.

from custom_components.alpha_ems_manager.const import (  # noqa: E402
    CONF_EV_CHARGE_STOP_ENABLED,
)
from custom_components.alpha_ems_manager.ems.insight.ev_metrics import (  # noqa: E402
    expected_cost_eur,
)
from custom_components.alpha_ems_manager.ems.planner.ev_inputs import (  # noqa: E402
    stop_mask,
)

NIGHT_N = 40
NIGHT_DEPART = 36  # 07:00
NIGHT_STOP = 18  # 02:30
NIGHT_NOW = datetime(2027, 1, 15, 22, 0, tzinfo=TZ)
NIGHT_STOP_OPTIONS = {CONF_EV_CHARGE_STOP_ENABLED: True}  # default stop time 02:30


def _night_loads(stop: bool):
    window = None
    if stop:
        window = stop_mask(
            NIGHT_NOW, NIGHT_STOP_OPTIONS, NIGHT_N, timedelta(minutes=15)
        )
        assert window is not None and not window[NIGHT_STOP]
    ev = _ev(
        steps=NIGHT_N,
        departure_step=NIGHT_DEPART,
        required_kwh=10.0,
        soft_target_kwh=10.0,
        window_mask=window,
    )
    boiler = _boiler(
        steps=NIGHT_N,
        start_temp_c=47.0,
        t_min_c=54.0,
        t_amb_c=(15.0,) * NIGHT_N,
        draw_kwh_th=(0.0,) * NIGHT_N,
    )
    return [ev, boiler]


def _night(
    *, stop: bool = True, window: float | None = None, exclusive: bool = True, **kw
) -> Problem:
    """The base night (case c); ``window`` puts a negative all-in price at 00:00."""
    prices = [0.20 if t < 32 else 0.30 for t in range(NIGHT_N)]
    if window is not None:
        for t in range(8, 12):
            prices[t] = window
    base = {
        "steps": NIGHT_N,
        "import_price": prices,
        "export_price": [-0.6] * NIGHT_N,
        "all_in_import_price": prices if exclusive else None,
        "load_kwh": [
            0.1 if t < 32 else 1.0 for t in range(NIGHT_N)
        ],  # 8 kWh from 06:00
        "pv_kwh": [0.0] * NIGHT_N,
        "soc0_kwh": 1.0,  # room for the 8 kWh grid-charge need up to 90 %
        "max_import_kw": MAX_IMPORT_KW,
        "boiler_before_ev": True,
    }
    base.update(kw)
    return replace(_flat_night(_night_loads(stop), **base), steps=NIGHT_N)


def _first(mask) -> int | None:
    hits = np.flatnonzero(mask)
    return int(hits[0]) if len(hits) else None


def _plan_cost(plan, problem) -> float:
    kwh = [s.import_kwh for s in plan.steps]
    return expected_cost_eur(kwh, list(problem.import_price), DT)


def _night_guards(plan, problem) -> list[str]:
    """Names of the guard assertions the plan violates (empty = all hold)."""
    _grid, ev, boiler = _flags(plan, problem)
    failed = []
    prices = problem.all_in_import_price or problem.import_price
    if any(t in _overlaps(plan, problem) and prices[t] >= 0.0 for t in range(NIGHT_N)):
        failed.append("exclusivity")
    if ev[NIGHT_STOP:].any():
        failed.append("stop")
    first_ev = _first(ev)
    if first_ev is not None and boiler[first_ev:].any():
        failed.append("ordering")
    if any(_device_kw(plan, problem, t) > MAX_IMPORT_KW + 1e-4 for t in range(NIGHT_N)):
        failed.append("limit")
    return failed


def test_night_base_fixture_keeps_every_guard_and_all_three_loads_run() -> None:
    problem = _night()
    plan = solve_plan(problem)
    assert plan.status == "Optimal"
    grid, ev, boiler = _flags(plan, problem)
    assert grid.any() and ev.any() and boiler.any()  # not just switched off
    # AC-2: no two of grid charge, EV and boiler in a quarter at all-in >= 0
    assert _overlaps(plan, problem) == []
    # AC-3: no EV quarter at or after 02:30, boiler strictly before the first EV one
    assert not ev[NIGHT_STOP:].any()
    assert boiler[_first(ev) :].any() == False  # noqa: E712
    # AC-5: the summed power stays within 14 kW in every quarter
    for t in range(NIGHT_N):
        assert _device_kw(plan, problem, t) <= MAX_IMPORT_KW + 1e-4, t
    assert _night_guards(plan, problem) == []


def test_night_exclusive_plan_costs_at_most_015_more_than_the_overlapping_one() -> None:
    # AC-6: baseline = the same problem with the exclusivity switched off.
    problem = _night()
    exclusive = solve_plan(problem)
    baseline_problem = _night(exclusive=False)
    baseline = solve_plan(baseline_problem)
    delta = _plan_cost(exclusive, problem) - _plan_cost(baseline, baseline_problem)
    assert delta < 0.15
    # the EV need is still met before the stop in the exclusive plan
    assert exclusive.comfort_slack_kwh.get("ev", 0.0) <= 1e-6


def test_night_mutation_without_exclusivity_shows_two_active_loads() -> None:
    # AC-1 (i): all_in_import_price=None disables the rule. The ordering is
    # switched off as well, so the exclusivity guard is the only one in play (the
    # ordering keeps boiler and EV apart on its own); loads then share quarters.
    problem = _night(exclusive=False, boiler_before_ev=False)
    plan = solve_plan(problem)
    assert _overlaps(plan, problem)
    guarded = replace(problem, all_in_import_price=[0.20] * NIGHT_N)
    assert "exclusivity" in _night_guards(plan, guarded)
    # the same fixture with the rule on is clean
    assert _night_guards(solve_plan(_night()), _night()) == []


def test_night_mutation_without_the_ordering_puts_the_boiler_after_the_ev() -> None:
    problem = _night(boiler_before_ev=False)
    assert "ordering" in _night_guards(solve_plan(problem), problem)


def test_night_mutation_without_the_stop_time_shows_an_ev_quarter_after_0230() -> None:
    # AC-1 (ii): without the stop time the EV charges at or after 02:30.
    problem = _night(stop=False)
    plan = solve_plan(problem)
    _grid, ev, _boiler_flags = _flags(plan, problem)
    assert ev[NIGHT_STOP:].any()
    assert "stop" in _night_guards(plan, problem)


@pytest.mark.parametrize("case", ["a", "b", "d", "e", "f"])
def test_night_cases_a_to_f_end_to_end(case: str) -> None:
    # Case c is the base fixture above.
    pv = [4.0 if 8 <= t < 12 else 0.0 for t in range(NIGHT_N)]
    if case == "a":
        problem = _night(window=-0.20, pv_kwh=pv)
    elif case == "b":
        problem = _night(window=-0.20)
    elif case == "d":  # too small to cover losses and wear: the battery starts full
        problem = _night(
            window=-0.002, soc0_kwh=9.0, battery=replace(BAT, wear_eur_per_dc_kwh=0.4)
        )
    elif case == "e":
        bare = [-0.05 if 8 <= t < 12 else 0.20 for t in range(NIGHT_N)]
        problem = replace(_night(), import_price=bare)
        assert min(bare) < 0.0 and min(problem.all_in_import_price) > 0.0
    else:
        problem = _night(window=-0.30, battery=replace(BAT, wear_eur_per_dc_kwh=0.05))
    plan = solve_plan(problem)
    assert plan.status == "Optimal"
    overlaps = _overlaps(plan, problem)
    allowed = {t for t in range(NIGHT_N) if problem.all_in_import_price[t] < 0.0}
    assert set(overlaps) <= allowed
    _grid, ev, _boiler_flags = _flags(plan, problem)
    if case == "a":  # the PV surplus window is used by the EV, no grid charge needed
        assert ev[8:12].any()
    elif case in ("b", "f"):
        assert overlaps  # simultaneity pays at a clearly negative all-in price
    else:
        assert overlaps == []
    assert not ev[NIGHT_STOP:].any()
    for t in range(NIGHT_N):
        assert _device_kw(plan, problem, t) <= MAX_IMPORT_KW + 1e-4, t


def test_2027_ev_avoids_the_expensive_block_and_still_gets_its_need() -> None:
    # 2027 regime (no netting): 0.20 everywhere except 0.45 in quarters 8-15.
    block = range(8, 16)
    market = [0.45 if t in block else 0.20 for t in range(N)]
    imp, _exp = _all_in(market)
    cheap = min(imp)
    assert max(imp[t] for t in block) > cheap  # the block really is expensive
    ev = _ev(
        departure_step=N - 1,
        required_kwh=6.0,
        soft_target_kwh=6.0,
        power_max_kw=7.0,
    )
    problem = _flat_night(
        [ev],
        import_price=imp,
        all_in_import_price=imp,
        load_kwh=[0.1] * N,
        max_import_kw=MAX_IMPORT_KW,
    )
    plan = solve_plan(problem)
    assert plan.status == "Optimal"
    ev_kwh = list(plan.loads["ev"])
    # AC-2: nothing in the expensive block
    assert all(ev_kwh[t] <= 1e-6 for t in block), [ev_kwh[t] for t in block]
    # AC-3: the need is delivered, and every EV quarter has the lowest price
    assert plan.comfort_slack_kwh.get("ev", 0.0) <= 1e-6
    assert sum(ev_kwh) >= 6.0 - 1e-6
    for t, kwh in enumerate(ev_kwh):
        if kwh > 1e-6:
            assert imp[t] <= cheap + 1e-9, (t, imp[t])
