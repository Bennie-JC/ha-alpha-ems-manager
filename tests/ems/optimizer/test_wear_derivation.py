"""Wear derivation and the one resolver (synthetic numbers only)."""

from __future__ import annotations

import itertools

import pytest

from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_EXPECTED_LIFE_CYCLES,
    CONF_BATTERY_INVESTMENT_EUR,
    CONF_BATTERY_RESIDUAL_VALUE_PERCENT,
    CONF_BATTERY_SUBSIDY_EUR,
    CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
    CONF_BATTERY_WARRANTY_CYCLES,
    CONF_BATTERY_WEAR_BASIS,
    DEFAULT_BATTERY_RESIDUAL_VALUE_PERCENT,
    DEFAULT_BATTERY_WARRANTY_CYCLES,
    FALLBACK_WEAR_EUR_PER_DC_KWH,
    WARRANTY_SOURCE_USER_OPTION,
    WARRANTY_TERMS,
)
from custom_components.alpha_ems_manager.ems.insight.wear_exposure import (
    WearExposureState,
    _new_day,
    cycles_per_year_estimate,
)
from custom_components.alpha_ems_manager.ems.optimizer.margins import (
    wear_dc_from_ac_option,
)
from custom_components.alpha_ems_manager.ems.optimizer.wear_derivation import (
    calendar_marginal_factor,
    derive_wear_eur_per_dc_kwh,
    derive_wear_eur_per_kwh_throughput,
    resolve_expected_life_cycles,
    warranty_terms,
)
from custom_components.alpha_ems_manager.ems.optimizer.wear_derivation import (
    resolve_wear_dc as _resolve_wear_dc,
)

#: A cycles-per-year estimate far above the calendar pace: marginal factor 1.0
#: (the plain average). Tests of other behaviour use it when they pass no
#: estimate, because an unknown estimate now means the prior of 365 per year.
PLAIN_CPY = 1000.0


def resolve_wear_dc(*args, **kwargs):
    if len(args) < 7 and "cpy_est" not in kwargs:
        kwargs["cpy_est"] = PLAIN_CPY
    return _resolve_wear_dc(*args, **kwargs)


OPTS = {CONF_BATTERY_INVESTMENT_EUR: 10000.0, CONF_BATTERY_SUBSIDY_EUR: 0.0}


def test_formula_matches_the_worked_example() -> None:
    got = derive_wear_eur_per_dc_kwh(10000, 0, 40, 3110, 20)
    assert got == pytest.approx(6000 / (3110 * 20))
    assert got == pytest.approx(0.0965, abs=1e-4)


def test_subsidy_lowers_the_net_price() -> None:
    plain = derive_wear_eur_per_dc_kwh(10000, 0, 40, 3110, 20)
    assert derive_wear_eur_per_dc_kwh(10000, 2000, 40, 3110, 20) == pytest.approx(
        plain * 0.8
    )
    assert derive_wear_eur_per_dc_kwh(1000, 5000, 40, 3110, 20) == 0.0


@pytest.mark.parametrize(
    ("cycles", "capacity", "residual"),
    [(0, 20, 40), (-1, 20, 40), (3110, 0, 40), (3110, -5, 40), (3110, 20, 101)],
)
def test_invalid_inputs_raise(cycles, capacity, residual) -> None:
    with pytest.raises(ValueError, match="must"):
        derive_wear_eur_per_dc_kwh(10000, 0, residual, cycles, capacity)


@pytest.mark.parametrize(("eta_c", "eta_d"), [(1.0, 1.0), (0.95, 0.95), (0.8, 0.9)])
def test_derived_value_is_independent_of_efficiencies(eta_c, eta_d) -> None:
    got = resolve_wear_dc(OPTS, 20.0, "option", eta_c, eta_d)
    assert got.source == "derived"
    assert got.eur_per_dc_kwh == pytest.approx(10000 / (10000 * 20))
    assert got.inputs["capacity_source"] == "option"
    assert got.inputs["warranty_cycles"] == 10000
    assert got.inputs["residual_value_percent"] == 0


def test_residual_applied_flag_in_derived_branch() -> None:
    options = {**OPTS, CONF_BATTERY_RESIDUAL_VALUE_PERCENT: 25}
    got = resolve_wear_dc(options, 20.0, "option", 1.0, 1.0)
    assert got.source == "derived"
    assert got.inputs["residual_applied_in_wear"] is True
    assert got.inputs["residual_value_percent"] == 25


@pytest.mark.parametrize(
    ("options", "capacity"),
    [({**OPTS, CONF_BATTERY_INVESTMENT_EUR: 0.0}, 20.0), (OPTS, 0.0)],
)
def test_residual_applied_flag_in_fallback_branch(options, capacity) -> None:
    got = resolve_wear_dc(options, capacity, "option", 1.0, 1.0)
    assert got.source == "fallback"
    assert got.inputs["residual_applied_in_wear"] is False
    assert got.inputs.get("residual_value_percent") is None
    assert "residual_value_percent" in got.inputs["warranty_terms"]


def test_system_capacity_is_reported_and_used() -> None:
    got = resolve_wear_dc(OPTS, 18.0, "system", 0.95, 0.95)
    assert got.eur_per_dc_kwh == pytest.approx(10000 / (10000 * 18))
    assert got.inputs["capacity_source"] == "system"


def test_options_for_cycles_and_residual_are_used() -> None:
    options = {
        **OPTS,
        CONF_BATTERY_WARRANTY_CYCLES: 6000,
        CONF_BATTERY_RESIDUAL_VALUE_PERCENT: 0,
        CONF_BATTERY_SUBSIDY_EUR: 4000.0,
    }
    got = resolve_wear_dc(options, 10.0, "option", 1.0, 1.0)
    assert got.eur_per_dc_kwh == pytest.approx(6000 / (6000 * 10))


@pytest.mark.parametrize(
    "options",
    [
        {CONF_BATTERY_INVESTMENT_EUR: 0.0},
        {CONF_BATTERY_INVESTMENT_EUR: 5000.0, CONF_BATTERY_SUBSIDY_EUR: 5000.0},
        {CONF_BATTERY_INVESTMENT_EUR: 5000.0, CONF_BATTERY_SUBSIDY_EUR: 7000.0},
    ],
)
def test_no_net_investment_gives_exactly_the_fallback(options) -> None:
    got = resolve_wear_dc(options, 20.0, "option", 0.95, 0.95)
    assert got.eur_per_dc_kwh == FALLBACK_WEAR_EUR_PER_DC_KWH == 0.06
    assert got.source == "fallback"


@pytest.mark.parametrize("capacity", [None, 0.0, -3.0, float("nan")])
def test_unknown_capacity_gives_the_fallback(capacity) -> None:
    got = resolve_wear_dc(OPTS, capacity, "option", 0.95, 0.95)
    assert (got.eur_per_dc_kwh, got.source) == (0.06, "fallback")


@pytest.mark.parametrize("bad", [0, 99, 20001, "x", True, None])
def test_out_of_bounds_cycles_use_the_default(bad) -> None:
    got = resolve_wear_dc(
        {**OPTS, CONF_BATTERY_WARRANTY_CYCLES: bad}, 20.0, "option", 1.0, 1.0
    )
    assert got.eur_per_dc_kwh == pytest.approx(10000 / (10000 * 20))


AVERAGE = 10000 / (10000 * 20)


def _resolve(options, ratio=None, eta=1.0, raise_=None, capacity=20.0):
    return resolve_wear_dc(
        options, capacity, "option", eta, eta, raise_, ratio, evidence_days=30
    )


def test_cpy_scales_the_average_by_the_calendar_factor() -> None:
    values = []
    for cpy in (200.0, 400.0, 600.0):
        got = _resolve(OPTS, cpy)
        assert got.source == "derived"
        factor = cpy / (10000 / 15)
        assert got.eur_per_dc_kwh == pytest.approx(AVERAGE * factor)
        assert got.inputs["cpy_est"] == cpy
        assert got.inputs["marginal_factor"] == pytest.approx(factor)
        assert got.inputs["average_eur_per_dc_kwh"] == pytest.approx(AVERAGE)
        values.append(got.eur_per_dc_kwh)
    assert values == sorted(set(values))


def test_calendar_marginal_factor_clamps_and_is_total() -> None:
    f = calendar_marginal_factor
    assert f(333.3333333, 10000, 15, 0.25) == pytest.approx(0.5)
    assert f(10.0, 10000, 15, 0.25) == 0.25
    assert f(5000.0, 10000, 15, 0.25) == 1.0
    for bad in (None, float("nan"), float("inf"), -1, "x", True):
        assert f(bad, 10000, 15, 0.25) == 1.0
    assert f(300, 0, 15, 0.25) == 1.0
    assert f(300, 10000, 0, 0.25) == 1.0
    assert f(300, 10000, 15, None) == 1.0


def test_calendar_options_apply_and_bad_values_use_the_defaults() -> None:
    got = _resolve({**OPTS, "calendar_life_years": 30}, 300.0)
    assert got.inputs["marginal_factor"] == pytest.approx(300 / (10000 / 30))
    got = _resolve({**OPTS, "marginal_wear_floor": 0.8}, 100.0)
    assert got.inputs["marginal_factor"] == 0.8
    got = _resolve(
        {**OPTS, "calendar_life_years": 999, "marginal_wear_floor": "x"}, 300.0
    )
    assert got.inputs["calendar_life_years"] == 15
    assert got.inputs["marginal_wear_floor"] == 0.25


@pytest.mark.parametrize("bad", [None, float("nan"), -1.0])
def test_unknown_ratio_uses_the_fixed_prior_never_factor_one(bad) -> None:
    got = _resolve(OPTS, bad)
    prior = _resolve(OPTS, 365.0)
    expected = calendar_marginal_factor(
        365.0, got.inputs["expected_life_cycles"], 15, got.inputs["marginal_wear_floor"]
    )
    assert got.inputs["marginal_factor"] == expected
    assert got.inputs["marginal_factor"] < 1.0
    assert got.eur_per_dc_kwh == prior.eur_per_dc_kwh
    assert got.inputs["cpy_est_applied"] == 365.0
    assert got.inputs["cpy_est"] is None or got.inputs["cpy_est"] == bad


def test_unknown_prior_equals_the_exposure_prior_per_year() -> None:
    from custom_components.alpha_ems_manager.ems.insight.wear_exposure import (
        CPY_PRIOR_CYCLES_PER_DAY,
    )
    from custom_components.alpha_ems_manager.ems.optimizer.wear_derivation import (
        UNKNOWN_CPY_PRIOR_CYCLES_PER_YEAR,
    )

    assert UNKNOWN_CPY_PRIOR_CYCLES_PER_YEAR == 365 * CPY_PRIOR_CYCLES_PER_DAY


def test_no_ratio_uses_the_prior_and_keeps_the_raw_estimate_none() -> None:
    got = _resolve(OPTS, None)
    assert got.eur_per_dc_kwh == pytest.approx(AVERAGE * got.inputs["marginal_factor"])
    assert got.inputs["cpy_est"] is None
    assert _resolve_wear_dc(OPTS, 20.0, "option", 1, 1).eur_per_dc_kwh == (
        got.eur_per_dc_kwh
    )


def test_a_stored_value_above_the_derived_one_is_a_binding_floor() -> None:
    options = {**OPTS, CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 0.2}
    got = _resolve(options, eta=0.9, raise_=1.5)
    floor_dc = wear_dc_from_ac_option(0.2, 0.9, 0.9)
    assert floor_dc > AVERAGE * 1.5
    assert got.source == "floor"
    assert got.eur_per_dc_kwh == pytest.approx(floor_dc)
    assert got.inputs["floor_binding"] is True
    assert got.inputs["floor_eur_per_ac_kwh"] == 0.2
    assert got.inputs["floor_eur_per_dc_kwh"] == pytest.approx(floor_dc)
    # The alias carries the stored AC number for older readers.
    assert got.inputs["override_eur_per_ac_kwh"] == 0.2


def test_a_stored_value_below_the_derived_one_leaves_the_derived_one() -> None:
    options = {**OPTS, CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 0.02}
    got = _resolve(options, eta=0.95, raise_=1.5)
    plain = _resolve(OPTS, eta=0.95, raise_=1.5)
    assert got.source == "derived"
    assert got.eur_per_dc_kwh == pytest.approx(plain.eur_per_dc_kwh)
    assert got.inputs["floor_binding"] is False
    assert got.inputs["floor_eur_per_ac_kwh"] == 0.02
    assert got.inputs["floor_eur_per_dc_kwh"] == pytest.approx(
        wear_dc_from_ac_option(0.02, 0.95, 0.95)
    )


@pytest.mark.parametrize("stored", [0.0, -0.05, "0.2", True, None, float("nan")])
@pytest.mark.parametrize("opts", [OPTS, {}])
def test_a_zero_or_unusable_stored_value_is_inert(stored, opts) -> None:
    got = _resolve({**opts, CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: stored}, 0.6)
    plain = _resolve(opts, 0.6)
    assert (got.eur_per_dc_kwh, got.source) == (plain.eur_per_dc_kwh, plain.source)
    assert got.inputs["floor_binding"] is False
    assert got.inputs["floor_eur_per_ac_kwh"] is None
    assert got.inputs["floor_eur_per_dc_kwh"] is None


@pytest.mark.parametrize(
    ("stored", "expected", "source"),
    [
        (None, FALLBACK_WEAR_EUR_PER_DC_KWH, "fallback"),
        (0.0, FALLBACK_WEAR_EUR_PER_DC_KWH, "fallback"),
        (0.03, FALLBACK_WEAR_EUR_PER_DC_KWH, "fallback"),
        (0.2, 0.4, "floor"),
    ],
)
def test_unknown_investment_is_max_of_fallback_and_floor(
    stored, expected, source
) -> None:
    options = {CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: stored}
    got = resolve_wear_dc(options, None, "option", 1.0, 1.0)
    assert (got.eur_per_dc_kwh, got.source) == (pytest.approx(expected), source)
    assert got.inputs["floor_binding"] is (source == "floor")


def test_existing_warranty_cycles_option_migrates_to_expected_life() -> None:
    legacy = resolve_wear_dc(
        {**OPTS, CONF_BATTERY_WARRANTY_CYCLES: 6000}, 10.0, "option", 1.0, 1.0
    )
    assert resolve_expected_life_cycles({CONF_BATTERY_WARRANTY_CYCLES: 6000}) == 6000
    assert legacy.eur_per_dc_kwh == pytest.approx(10000 / (6000 * 10))
    assert legacy.inputs["warranty_cycles"] == 6000


def test_wear_value_unchanged_after_migration() -> None:
    old = resolve_wear_dc(
        {**OPTS, CONF_BATTERY_WARRANTY_CYCLES: 4000}, 10.0, "option", 1.0, 1.0
    )
    new = resolve_wear_dc(
        {**OPTS, CONF_BATTERY_EXPECTED_LIFE_CYCLES: 4000}, 10.0, "option", 1.0, 1.0
    )
    assert old.eur_per_dc_kwh == new.eur_per_dc_kwh


def test_new_key_wins_when_both_set() -> None:
    opts = {CONF_BATTERY_EXPECTED_LIFE_CYCLES: 5000, CONF_BATTERY_WARRANTY_CYCLES: 7000}
    assert resolve_expected_life_cycles(opts) == 5000


@pytest.mark.parametrize("bad", [0, 99, 20001, "x", True, None])
def test_out_of_range_new_key_falls_back(bad) -> None:
    with_legacy = {
        CONF_BATTERY_EXPECTED_LIFE_CYCLES: bad,
        CONF_BATTERY_WARRANTY_CYCLES: 7000,
    }
    assert resolve_expected_life_cycles(with_legacy) == 7000
    assert (
        resolve_expected_life_cycles({CONF_BATTERY_EXPECTED_LIFE_CYCLES: bad}) == 10000
    )
    both_bad = {**with_legacy, CONF_BATTERY_WARRANTY_CYCLES: 5}
    assert resolve_expected_life_cycles(both_bad) == 10000


@pytest.mark.parametrize(
    "key", [CONF_BATTERY_EXPECTED_LIFE_CYCLES, CONF_BATTERY_WARRANTY_CYCLES]
)
def test_warranty_terms_keep_3110_when_life_option_set(key) -> None:
    t = warranty_terms({key: 2500})["guaranteed_throughput_cycles"]
    assert (t.value, t.status) == (3110, "confirmed")


def test_the_inputs_carry_the_sourced_warranty_terms() -> None:
    options = {**OPTS, CONF_BATTERY_WARRANTY_CYCLES: 2500}
    got = _resolve(options)
    table = warranty_terms(options)
    terms = got.inputs["warranty_terms"]
    assert set(terms) == {
        "warranty_years",
        "guaranteed_throughput_cycles",
        "end_of_warranty_capacity_percent",
        "residual_value_percent",
        "product_family",
    }
    for name, term in table.items():
        assert terms[name] == {
            "value": term.value,
            "source": term.source,
            "status": term.status,
        }
    # The life option never overrides the sourced warranty throughput.
    assert terms["guaranteed_throughput_cycles"]["value"] == 3110
    assert terms["guaranteed_throughput_cycles"]["status"] == "confirmed"
    assert got.inputs["warranty_cycles"] == 2500
    assert got.inputs["warranty_years"] == terms["warranty_years"]["value"] == 10


def test_capacity_raise_scales_the_derived_value_within_bounds() -> None:
    base = 10000 / (10000 * 20)
    assert resolve_wear_dc(OPTS, 20.0, "option", 1, 1, 1.3).eur_per_dc_kwh == (
        pytest.approx(base * 1.3)
    )
    assert resolve_wear_dc(OPTS, 20.0, "option", 1, 1, 5.0).eur_per_dc_kwh == (
        pytest.approx(base * 2.0)
    )
    assert resolve_wear_dc(OPTS, 20.0, "option", 1, 1, None).eur_per_dc_kwh == (
        pytest.approx(base)
    )


def _coordinator(options, learned_kwh):
    from types import SimpleNamespace

    return SimpleNamespace(
        config=SimpleNamespace(
            battery_capacity_kwh=20.0, battery_round_trip_efficiency_percent=90.0
        ),
        entry=SimpleNamespace(data={}, options=options),
        learned_battery=SimpleNamespace(capacity_kwh=learned_kwh),
    )


def test_every_reader_gets_the_derived_value_and_capacity_source() -> None:
    from custom_components.alpha_ems_manager.ems_bridge import (
        resolved_wear_dc,
        snapshot_from_coordinator,
        wear_for_battery,
    )
    from custom_components.alpha_ems_manager.ems_runner import _configured_wear_dc

    system = _coordinator(OPTS, 18.0)
    got = resolved_wear_dc(system)
    assert got.source == "derived" and got.inputs["capacity_source"] == "system"
    # Wear is derived on the usable window (10 % floor planned as its rounded
    # write floor of 11 %, 100 % ceiling).
    # No cycles estimate in the fixture: the unknown-estimate prior applies.
    factor = got.inputs["marginal_factor"]
    assert got.eur_per_dc_kwh == pytest.approx(10000 / (10000 * 18.0 * 0.89) * factor)
    assert _configured_wear_dc(system) == got.eur_per_dc_kwh

    option = _coordinator(OPTS, None)  # no learned capacity
    got = resolved_wear_dc(option)
    assert got.inputs["capacity_source"] == "option"
    factor = got.inputs["marginal_factor"]
    assert got.eur_per_dc_kwh == pytest.approx(10000 / (10000 * 20.0 * 0.89) * factor)
    # An out-of-range learned capacity is not used.
    odd = resolved_wear_dc(_coordinator(OPTS, 2.0))
    assert odd.inputs["capacity_source"] == "option"

    # The planner and missed-value path read the same value from the snapshot.
    from datetime import UTC, datetime

    coord = system
    coord.config.battery_min_soc_percent = 10.0
    coord.config.battery_max_charge_kw = 5.0
    coord.config.battery_max_discharge_kw = 5.0
    snap = snapshot_from_coordinator(coord, datetime(2027, 1, 5, tzinfo=UTC))
    from custom_components.alpha_ems_manager.ems_bridge import _battery

    battery = _battery(snap)
    assert battery is not None
    planned = wear_for_battery(snap, battery)
    assert planned.eur_per_dc_kwh == pytest.approx(
        resolved_wear_dc(system).eur_per_dc_kwh
    )
    assert planned.source == "derived"


# --- one unit (EUR per kWh throughput) and a single count ------------------------


def test_defaults_give_0_0214_eur_per_kwh_throughput() -> None:
    got = resolve_wear_dc({}, 22.8, "system", 1.0, 1.0)
    assert got.source == "derived"
    assert got.eur_per_kwh_throughput == pytest.approx(9750 / (10000 * 22.8 * 2))
    assert got.eur_per_kwh_throughput == pytest.approx(0.0214, abs=5e-5)
    # The discharge-leg carrier holds the charge leg too: exactly twice.
    assert got.eur_per_dc_kwh == pytest.approx(2 * got.eur_per_kwh_throughput)
    assert derive_wear_eur_per_kwh_throughput(9750, 0, 0, 10000, 22.8) == (
        pytest.approx(got.eur_per_kwh_throughput)
    )


def test_one_cycle_is_charged_wear_exactly_once() -> None:
    from custom_components.alpha_ems_manager.ems.assets.battery import (
        BatterySpec,
        EfficiencyBand,
    )
    from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

    from ..lp_scenario_helpers import STEPS_PER_DAY, make_problem

    res = resolve_wear_dc({}, 8.0, "system", 1.0, 1.0)
    bat = BatterySpec(
        capacity_kwh=8.0,
        min_soc_frac=0.0,
        max_soc_frac=1.0,
        max_charge_kw=4.0,
        max_discharge_kw=4.0,
        bands=(EfficiencyBand(4.0, 1.0, 1.0),),
        wear_eur_per_dc_kwh=res.eur_per_dc_kwh,
    )
    half = STEPS_PER_DAY // 2
    price = [0.0] * half + [0.5] * half
    problem = make_problem(
        price, price, [0.0] * STEPS_PER_DAY, [0.0] * STEPS_PER_DAY, bat, 0.0, None
    )
    sol = build_and_solve(problem)
    assert sol.status == "Optimal"
    charged = sum(sol.charge_ac_kwh)
    discharged = sum(sol.discharge_ac_kwh)
    assert discharged > 1.0 and charged == pytest.approx(discharged, abs=1e-6)
    # Charge and discharge each at the throughput rate, summed once: the LP wear
    # term is 2 x E x rate, not 4 x E x rate.
    rate = res.eur_per_kwh_throughput
    assert sol.term_values["wear"] == pytest.approx(rate * (charged + discharged))
    assert sol.term_values["wear"] == pytest.approx(2 * discharged * rate)


def test_provenance_key_and_unit_string_are_stable() -> None:
    from custom_components.alpha_ems_manager.ems.optimizer.params import (
        PARAM_WEAR,
        provenance_report,
    )

    res = resolve_wear_dc({}, 22.8, "system", 1.0, 1.0)
    wear = provenance_report({}, None, None, res)["wear"]
    assert PARAM_WEAR == "wear"
    assert wear["unit"] == "EUR/kWh throughput"
    assert wear["source"] == "derived"
    assert wear["value"] == pytest.approx(9750 / (10000 * 22.8 * 2))
    floored = resolve_wear_dc(
        {CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 0.5}, 22.8, "system", 1.0, 1.0
    )
    report = provenance_report({}, None, None, floored)["wear"]
    assert report["source"] == "floor"
    assert report["unit"] == "EUR/kWh throughput"


def test_calendar_term_never_changes_the_marginal_wear_value() -> None:
    """AC-3: the calendar report is display only; the LP value is the same."""
    from custom_components.alpha_ems_manager.ems.insight.wear_exposure import (
        calendar_ageing_report,
    )

    options = {"battery_investment_eur": 8000.0, "battery_warranty_cycles": 4000}
    before = resolve_wear_dc(options, 10.0, "system", 0.95, 0.95).eur_per_dc_kwh
    report = calendar_ageing_report({}, 10.0, 4000, 10, 8000.0, 40, 0.3)
    after = resolve_wear_dc(options, 10.0, "system", 0.95, 0.95).eur_per_dc_kwh
    assert report["calendar_eur_per_day"] > 0
    assert before == after
    import inspect

    assert not any(
        "calendar" in name for name in inspect.signature(resolve_wear_dc).parameters
    )


@pytest.mark.parametrize(
    ("option", "expected", "from_option"),
    [
        (0, 0, True),
        (40, 40, True),
        (25.5, 25.5, True),
        (None, DEFAULT_BATTERY_RESIDUAL_VALUE_PERCENT, False),
        (-5, DEFAULT_BATTERY_RESIDUAL_VALUE_PERCENT, False),
        (150, DEFAULT_BATTERY_RESIDUAL_VALUE_PERCENT, False),
        ("x", DEFAULT_BATTERY_RESIDUAL_VALUE_PERCENT, False),
    ],
)
def test_warranty_terms_residual_matches_the_calculation(
    option, expected, from_option
) -> None:
    options = dict(OPTS)
    if option is not None:
        options[CONF_BATTERY_RESIDUAL_VALUE_PERCENT] = option
    term = warranty_terms(options)["residual_value_percent"]
    got = resolve_wear_dc(options, 10.0, "option", 1.0, 1.0)
    assert term.value == expected == got.inputs["residual_value_percent"]
    assert got.inputs["warranty_terms"]["residual_value_percent"]["value"] == expected
    if from_option:
        assert term.source == WARRANTY_SOURCE_USER_OPTION
    else:
        assert term.source == WARRANTY_TERMS["residual_value_percent"]["source"]
    # Derived wear unchanged: net * (1 - r/100) / (default cycles * capacity)
    assert got.eur_per_dc_kwh == pytest.approx(
        10000 * (1 - expected / 100) / (DEFAULT_BATTERY_WARRANTY_CYCLES * 10)
    )


def test_capacity_used_is_learned_inside_range() -> None:
    from custom_components.alpha_ems_manager.ems_bridge import resolved_wear_dc

    got = resolved_wear_dc(_coordinator(OPTS, 18.0)).inputs
    assert got["nominal_capacity_kwh"] == 20.0
    assert got["learned_capacity_kwh"] == 18.0
    assert got["capacity_kwh"] == 18.0
    assert got["used_capacity_kwh"] == pytest.approx(18.0 * 0.89)
    assert got["capacity_range_frac"] == [0.7, 1.05]


def test_capacity_falls_back_to_configured_outside_range() -> None:
    from custom_components.alpha_ems_manager.ems_bridge import resolved_wear_dc

    for learned in (10.0, 22.0):  # below 0.7 and above 1.05 of 20.0
        got = resolved_wear_dc(_coordinator(OPTS, learned)).inputs
        assert got["learned_capacity_kwh"] == learned
        assert got["capacity_kwh"] == got["nominal_capacity_kwh"] == 20.0
        assert got["used_capacity_kwh"] == pytest.approx(20.0 * 0.89)


def test_capacity_diagnostics_with_missing_learned() -> None:
    from custom_components.alpha_ems_manager.ems_bridge import resolved_wear_dc

    got = resolved_wear_dc(_coordinator(OPTS, None)).inputs
    assert got["learned_capacity_kwh"] is None
    assert got["capacity_kwh"] == got["nominal_capacity_kwh"] == 20.0
    assert got["used_capacity_kwh"] == pytest.approx(20.0 * 0.89)


def test_soh_reported_separately() -> None:
    from custom_components.alpha_ems_manager.ems_bridge import resolved_wear_dc

    got = resolved_wear_dc(_coordinator(OPTS, 18.0))
    assert got.inputs["soh_percent"] == pytest.approx(90.0)
    full = resolved_wear_dc(_coordinator(OPTS, 20.0))
    assert full.inputs["soh_percent"] == pytest.approx(100.0)
    assert full.inputs["wear_eur_per_dc_kwh_at_nominal_capacity"] == pytest.approx(
        full.eur_per_dc_kwh
    )


def test_wear_at_nominal_capacity_independent_of_fade() -> None:
    from custom_components.alpha_ems_manager.ems_bridge import resolved_wear_dc

    faded = resolved_wear_dc(_coordinator(OPTS, 18.0))
    fresh = resolved_wear_dc(_coordinator(OPTS, 20.0))
    nominal = "wear_eur_per_dc_kwh_at_nominal_capacity"
    assert faded.inputs[nominal] == pytest.approx(fresh.inputs[nominal])
    assert faded.inputs[nominal] == pytest.approx(faded.eur_per_dc_kwh * 0.9)
    assert faded.inputs["nominal_floor_binding"] is False
    # value is unchanged by the new inputs
    factor = faded.inputs["marginal_factor"]
    assert faded.eur_per_dc_kwh == pytest.approx(10000 / (10000 * 18.0 * 0.89) * factor)


def test_nominal_wear_respects_floor() -> None:
    from custom_components.alpha_ems_manager.ems_bridge import resolved_wear_dc

    # 0.0500 AC floor lies above the nominal wear (0.05 / 20 kWh ... 0.0500)
    opts = {**OPTS, "battery_throughput_cost_eur_per_kwh": 0.5}
    got = resolved_wear_dc(_coordinator(opts, 18.0))
    assert got.inputs["nominal_floor_binding"] is True
    assert got.inputs["wear_eur_per_dc_kwh_at_nominal_capacity"] == pytest.approx(
        got.inputs["floor_eur_per_dc_kwh"]
    )


def test_soh_null_without_learned_capacity() -> None:
    from custom_components.alpha_ems_manager.ems_bridge import resolved_wear_dc

    got = resolved_wear_dc(_coordinator(OPTS, None)).inputs
    assert got["soh_percent"] is None
    assert got["wear_eur_per_dc_kwh_at_nominal_capacity"] is not None
    bare = resolve_wear_dc(OPTS, None, "option", 1.0, 1.0).inputs
    assert bare["soh_percent"] is None
    assert bare["wear_eur_per_dc_kwh_at_nominal_capacity"] is None
    assert bare["nominal_floor_binding"] is False


def test_wear_value_unchanged_by_capacity_inputs() -> None:
    plain = resolve_wear_dc(OPTS, 18.0, "system", 0.95, 0.95, 1.2, 1.1)
    with_inputs = resolve_wear_dc(
        OPTS,
        18.0,
        "system",
        0.95,
        0.95,
        1.2,
        1.1,
        nominal_capacity_kwh=20.0,
        learned_capacity_kwh=18.0,
    )
    assert with_inputs.eur_per_dc_kwh == plain.eur_per_dc_kwh
    assert with_inputs.source == plain.source
    # The provenance call (params.py) passes no capacity inputs: both null.
    bare = resolve_wear_dc(OPTS, None, "option", 1.0, 1.0)
    assert bare.inputs["nominal_capacity_kwh"] is None
    assert bare.inputs["learned_capacity_kwh"] is None
    from custom_components.alpha_ems_manager.ems.optimizer.params import (
        provenance_report,
    )

    assert provenance_report(OPTS)["wear"]["inputs"]["learned_capacity_kwh"] is None


def _bound_and_marginal(cpy: float) -> tuple[float, float]:
    from custom_components.alpha_ems_manager.ems.optimizer.wear_derivation import (
        marginal_throughput_wear_eur_per_dc_kwh,
        throughput_bound_wear_eur_per_dc_kwh,
    )

    return (
        throughput_bound_wear_eur_per_dc_kwh(10000.0, 0.0, 20.0, 3110),
        marginal_throughput_wear_eur_per_dc_kwh(cpy * 10, 10000.0, 0.0, 20.0, 3110),
    )


@pytest.mark.parametrize("cpy", [100, 140, 250, 311, 400])
def test_marginal_and_throughput_bound_bases_use_the_p1520_values(cpy) -> None:
    bound, marginal = _bound_and_marginal(cpy)
    got = _resolve({**OPTS, CONF_BATTERY_WEAR_BASIS: "marginal"}, ratio=cpy)
    assert got.eur_per_dc_kwh == pytest.approx(marginal)
    assert got.inputs["wear_basis"] == "marginal"
    assert got.inputs["expected_cycles_over_warranty"] == cpy * 10
    assert got.inputs["wear_basis_eur_per_dc_kwh"] == pytest.approx(marginal)
    got = _resolve({**OPTS, CONF_BATTERY_WEAR_BASIS: "throughput_bound"}, ratio=cpy)
    assert got.eur_per_dc_kwh == pytest.approx(bound)
    assert got.inputs["wear_basis"] == "throughput_bound"


def test_new_bases_without_cpy_use_the_one_cycle_per_day_prior() -> None:
    got = _resolve({**OPTS, CONF_BATTERY_WEAR_BASIS: "marginal"})
    assert got.inputs["expected_cycles_over_warranty"] == 3650
    assert got.eur_per_dc_kwh == pytest.approx(_bound_and_marginal(365)[1])


def test_new_bases_still_take_the_capacity_raise() -> None:
    options = {**OPTS, CONF_BATTERY_WEAR_BASIS: "throughput_bound"}
    plain = _resolve(options, ratio=100)
    raised = _resolve(options, ratio=100, raise_=1.5)
    assert raised.eur_per_dc_kwh == pytest.approx(plain.eur_per_dc_kwh * 1.5)


@pytest.mark.parametrize("bad", [None, "", "gone", 3, True, ["marginal"]])
def test_an_invalid_or_missing_basis_is_current(bad) -> None:
    reference = _resolve(OPTS, ratio=100)
    got = _resolve({**OPTS, CONF_BATTERY_WEAR_BASIS: bad}, ratio=100)
    assert got.inputs["wear_basis"] == "current"
    assert got.eur_per_dc_kwh == reference.eur_per_dc_kwh
    assert got == _resolve(
        {**OPTS, CONF_BATTERY_WEAR_BASIS: "current"}, ratio=100
    )._replace(inputs=got.inputs)


@pytest.mark.parametrize("basis", ["marginal", "throughput_bound"])
def test_the_stored_floor_wins_over_the_new_bases_only_when_above(basis) -> None:
    options = {**OPTS, CONF_BATTERY_WEAR_BASIS: basis}
    derived = _resolve(options, ratio=100).eur_per_dc_kwh
    high = _resolve(
        {**options, CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: derived * 4}, ratio=100
    )
    assert high.source == "floor"
    assert high.inputs["floor_binding"] is True
    assert high.eur_per_dc_kwh > derived
    low = _resolve(
        {**options, CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: derived / 4}, ratio=100
    )
    assert low.source == "derived"
    assert low.inputs["floor_binding"] is False
    assert low.eur_per_dc_kwh == pytest.approx(derived)


def test_the_new_bases_leave_the_fallback_branch_unchanged() -> None:
    got = resolve_wear_dc(
        {**OPTS, CONF_BATTERY_WEAR_BASIS: "marginal"},
        0.0,
        "option",
        1.0,
        1.0,
        None,
        100,
    )
    assert got.eur_per_dc_kwh == FALLBACK_WEAR_EUR_PER_DC_KWH
    assert got.source == "fallback"


# --- continuity of the applied rate in the counted days (no evidence gate) ---

_CAP = 20.0


def _synthetic_days(n: int) -> dict[str, dict]:
    days = {}
    for i in range(n):
        cycles = 0.5 + (i % 3) * 0.5  # 0.5, 1.0, 1.5 cycles per day
        day = _new_day()
        day["step_quarters"] = 96
        day["quarters"] = 96
        day["throughput_kwh"] = cycles * 2 * _CAP
        days[f"2000-01-{i + 1:02d}"] = day
    return days


def _rate_for(days: dict[str, dict]) -> float:
    cpy, n = cycles_per_year_estimate(days, _CAP)
    got = resolve_wear_dc(OPTS, _CAP, "system", 1.0, 1.0, None, cpy, evidence_days=n)
    return got.eur_per_dc_kwh


def test_rate_is_continuous_in_the_counted_days() -> None:
    rates = [_rate_for(_synthetic_days(n)) for n in range(21)]
    for prev, nxt in itertools.pairwise(rates):
        assert abs(nxt - prev) / prev <= 0.08
    assert abs(rates[14] - rates[13]) / rates[13] <= 0.08


def test_blended_estimate_applies_below_the_old_evidence_gate() -> None:
    got = resolve_wear_dc(OPTS, 20.0, "system", 1.0, 1.0, None, 260.0, evidence_days=3)
    expected = calendar_marginal_factor(
        260.0,
        got.inputs["expected_life_cycles"],
        got.inputs["calendar_life_years"],
        got.inputs["marginal_wear_floor"],
    )
    assert got.inputs["marginal_factor"] == pytest.approx(expected)
    assert got.inputs["marginal_factor"] < 1.0
    assert got.inputs["cpy_est_applied"] == 260.0


def test_unknown_estimate_uses_the_prior() -> None:
    got = resolve_wear_dc(OPTS, 20.0, "system", 1.0, 1.0, None, None, evidence_days=3)
    assert got.inputs["marginal_factor"] < 1.0
    assert got.eur_per_dc_kwh == pytest.approx(
        got.inputs["average_eur_per_dc_kwh"] * got.inputs["marginal_factor"]
    )
    assert got.inputs["expected_cycles_over_warranty"] == pytest.approx(
        365.0 * got.inputs["warranty_years"]
    )


@pytest.mark.parametrize("cpy", [0.0, 100.0, 260.0, 900.0])
def test_expected_cycles_follow_the_blended_estimate(cpy) -> None:
    got = resolve_wear_dc(OPTS, 20.0, "system", 1.0, 1.0, None, cpy, evidence_days=2)
    assert got.inputs["expected_cycles_over_warranty"] == pytest.approx(
        cpy * got.inputs["warranty_years"]
    )


def test_restart_round_trip_and_counter_reset_stay_continuous() -> None:
    state = WearExposureState(days=_synthetic_days(16))
    restored = WearExposureState.from_dict(state.to_dict())
    assert _rate_for(restored.days) == pytest.approx(_rate_for(state.days), abs=1e-9)
    rates = [_rate_for(_synthetic_days(n)) for n in range(16, 2, -1)]
    for prev, nxt in itertools.pairwise(rates):
        assert abs(nxt - prev) / prev <= 0.08
    plain = resolve_wear_dc(OPTS, _CAP, "system", 1.0, 1.0, None, None)
    assert rates[-1] <= plain.eur_per_dc_kwh
