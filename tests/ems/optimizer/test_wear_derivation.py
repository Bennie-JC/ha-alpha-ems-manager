"""Wear derivation and the one resolver (synthetic numbers only)."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_INVESTMENT_EUR,
    CONF_BATTERY_RESIDUAL_VALUE_PERCENT,
    CONF_BATTERY_SUBSIDY_EUR,
    CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
    CONF_BATTERY_WARRANTY_CYCLES,
    FALLBACK_WEAR_EUR_PER_DC_KWH,
)
from custom_components.alpha_ems_manager.ems.optimizer.margins import (
    wear_dc_from_ac_option,
)
from custom_components.alpha_ems_manager.ems.optimizer.wear_derivation import (
    derive_wear_eur_per_dc_kwh,
    resolve_wear_dc,
)

OPTS = {CONF_BATTERY_INVESTMENT_EUR: 10000.0}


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
    assert got.eur_per_dc_kwh == pytest.approx(6000 / (3110 * 20))
    assert got.inputs["capacity_source"] == "option"
    assert got.inputs["warranty_cycles"] == 3110
    assert got.inputs["residual_value_percent"] == 40


def test_system_capacity_is_reported_and_used() -> None:
    got = resolve_wear_dc(OPTS, 18.0, "system", 0.95, 0.95)
    assert got.eur_per_dc_kwh == pytest.approx(6000 / (3110 * 18))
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
        {},
        None,
        {CONF_BATTERY_INVESTMENT_EUR: 0.0},
        {CONF_BATTERY_INVESTMENT_EUR: 5000.0, CONF_BATTERY_SUBSIDY_EUR: 5000.0},
        {CONF_BATTERY_INVESTMENT_EUR: 5000.0, CONF_BATTERY_SUBSIDY_EUR: 7000.0},
        {CONF_BATTERY_INVESTMENT_EUR: "junk"},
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
    assert got.eur_per_dc_kwh == pytest.approx(6000 / (3110 * 20))


def test_override_keeps_the_legacy_ac_meaning_and_wins_over_the_derivation() -> None:
    options = {**OPTS, CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 0.02}
    got = resolve_wear_dc(options, 20.0, "option", 0.9, 0.95, capacity_raise=1.5)
    assert got.source == "override"
    assert got.eur_per_dc_kwh == pytest.approx(wear_dc_from_ac_option(0.02, 0.9, 0.95))
    zero = resolve_wear_dc(
        {CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 0.0}, None, "option", 0.9, 0.9
    )
    assert (zero.eur_per_dc_kwh, zero.source) == (0.0, "override")


def test_capacity_raise_scales_the_derived_value_within_bounds() -> None:
    base = 6000 / (3110 * 20)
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
    assert got.eur_per_dc_kwh == pytest.approx(6000 / (3110 * 18.0))
    assert _configured_wear_dc(system) == got.eur_per_dc_kwh

    option = _coordinator(OPTS, None)  # no learned capacity
    got = resolved_wear_dc(option)
    assert got.inputs["capacity_source"] == "option"
    assert got.eur_per_dc_kwh == pytest.approx(6000 / (3110 * 20.0))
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
