"""One effective trade hurdle in the base LP."""

from __future__ import annotations

import numpy as np
import pytest

from custom_components.alpha_ems_manager.const import (
    DEFAULT_GRID_CHARGE_MARGIN_EUR_PER_KWH,
    DEFAULT_MINIMUM_TRADE_GAIN_EUR,
)
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    build_and_solve,
    effective_hurdle,
    explain,
)
from custom_components.alpha_ems_manager.ems.optimizer.margins import (
    wear_dc_from_ac_option,
)


def _bat(wear: float = 0.0) -> BatterySpec:
    return BatterySpec(
        capacity_kwh=10.0,
        min_soc_frac=0.0,
        max_soc_frac=1.0,
        bands=(EfficiencyBand(5.0, 0.95, 0.95),),
        wear_eur_per_dc_kwh=wear,
    )


def test_margins_are_not_stacked() -> None:
    assert effective_hurdle(0.0, 10.0, 0.04, 0.0, 1.0) == pytest.approx(0.04)
    assert effective_hurdle(0.5, 10.0, 0.04, 0.0, 1.0) == pytest.approx(0.05)


def test_wear_absorbs_the_margin() -> None:
    h = effective_hurdle(0.0, 10.0, 0.05, 0.06, 0.95)
    assert h == 0.0
    assert h + 0.06 * 0.95 == pytest.approx(0.057)
    h2 = effective_hurdle(0.0, 10.0, 0.10, 0.06, 0.95)
    assert h2 + 0.057 == pytest.approx(0.10)


def test_explain_names_the_binding_margin() -> None:
    assert explain(0.5, 10.0, 0.04, 0.0, 1.0) == "trade_gain"
    assert explain(0.0, 10.0, 0.04, 0.0, 1.0) == "grid_charge_margin"
    assert explain(0.0, 10.0, 0.05, 0.06, 0.95) == "wear"
    assert explain(0.0, 10.0, 0.0, 0.0, 0.95) == "none"


def test_explain_names_hold_threshold_and_export_margin() -> None:
    assert explain(0.0, 10.0, 0.04, 0.0, 1.0, hold_threshold_eur_kwh=0.05) == (
        "hold_threshold"
    )
    assert explain(0.0, 10.0, 0.04, 0.0, 1.0, export_margin_eur_kwh=0.05) == (
        "export_margin"
    )
    assert explain(0.0, 10.0, 0.0, 0.0, 1.0, hold_threshold_eur_kwh=0.02) == (
        "hold_threshold"
    )
    # tie between the two new ones goes to the hold threshold
    assert (
        explain(
            0.0,
            10.0,
            0.0,
            0.0,
            1.0,
            hold_threshold_eur_kwh=0.02,
            export_margin_eur_kwh=0.02,
        )
        == "hold_threshold"
    )
    # a smaller new margin does not take over from the existing binding one
    assert explain(0.5, 10.0, 0.04, 0.0, 1.0, hold_threshold_eur_kwh=0.02) == (
        "trade_gain"
    )
    assert explain(0.0, 10.0, 0.05, 0.06, 0.95, export_margin_eur_kwh=0.02) == "wear"
    assert explain(0.0, 10.0, 0.04, 0.0, 1.0, hold_threshold_eur_kwh=0.01) == (
        "grid_charge_margin"
    )
    with pytest.raises(ValueError, match="must"):
        explain(0.0, 10.0, 0.0, 0.0, 1.0, hold_threshold_eur_kwh=-0.01)


@pytest.mark.parametrize("bad", [(-1, 10, 0, 0, 1), (0, 0, 0, 0, 1), (0, 10, 0, 0, 0)])
def test_invalid_inputs_raise(bad) -> None:
    with pytest.raises(ValueError, match="must"):
        effective_hurdle(*bad)


def test_wear_conversion_worked_example() -> None:
    # Legacy wear 0.02 EUR per AC kWh, both efficiencies 0.95:
    #   1 / 0.95 = 1.0526316 (AC kWh drawn per DC kWh stored)
    #   0.95 + 1.0526316 = 2.0026316
    #   0.02 * 2.0026316 = 0.0400526 EUR per DC kWh discharged.
    got = wear_dc_from_ac_option(0.02, 0.95, 0.95)
    assert got == pytest.approx(0.02 * (0.95 + 1 / 0.95))
    assert got == pytest.approx(0.0400526, abs=1e-7)


def test_wear_conversion_edges() -> None:
    # eta = 1: 1/1 + 1 = 2, so exactly twice the option (charge and discharge leg).
    assert wear_dc_from_ac_option(0.03, 1.0, 1.0) == pytest.approx(0.06)
    # A negative option clamps to zero wear.
    assert wear_dc_from_ac_option(-0.05, 0.9, 0.9) == 0.0
    for bad in ((0.0, 0.9), (1.1, 0.9), (0.9, 0.0), (0.9, 1.1), (-0.5, 0.9)):
        with pytest.raises(ValueError, match="efficiencies"):
            wear_dc_from_ac_option(0.02, *bad)


def test_hurdle_positive_when_margin_exceeds_wear_and_zero_otherwise() -> None:
    # margin = max(1.0 / 10 = 0.10, 0.04) = 0.10; wear * eta = 0.02 * 0.9 = 0.018
    # hurdle = 0.10 - 0.018 = 0.082
    pos = effective_hurdle(1.0, 10.0, 0.04, 0.02, 0.9)
    assert pos == pytest.approx(0.082)
    assert pos + 0.02 * 0.9 == pytest.approx(max(0.10, 0.02 * 0.9))
    # margin = max(0, 0.03) = 0.03; wear * eta = 0.05 * 0.8 = 0.04 >= margin
    # so the LP's own wear already covers it and the extra hurdle is 0.
    zero = effective_hurdle(0.0, 10.0, 0.03, 0.05, 0.8)
    assert zero == 0.0
    # Never a sum: hurdle + wear * eta is the larger of margin and wear, not both.
    assert zero + 0.05 * 0.8 == pytest.approx(max(0.03, 0.05 * 0.8))
    # Boundary wear * eta == margin: 0.05 * 1.0 == 0.05 gives exactly 0.
    assert effective_hurdle(0.0, 10.0, 0.05, 0.05, 1.0) == 0.0


def test_trade_gain_is_spread_over_the_cycle_once() -> None:
    # 2.0 EUR per run over a 10 kWh cycle = 0.2 EUR per kWh, counted once.
    assert effective_hurdle(2.0, 10.0, 0.0, 0.0, 1.0) == pytest.approx(0.2)
    # Trade 0.2 and grid 0.05: the larger wins, they are not added (not 0.25).
    assert effective_hurdle(2.0, 10.0, 0.05, 0.0, 1.0) == pytest.approx(0.2)
    # Grid margin larger than the per-kWh trade share wins the other way.
    assert effective_hurdle(0.2, 10.0, 0.05, 0.0, 1.0) == pytest.approx(0.05)


@pytest.mark.parametrize(
    "bad",
    [
        (-0.1, 10, 0.0, 0.0, 1.0),  # negative gain
        (0.0, 10, -0.01, 0.0, 1.0),  # negative grid margin
        (0.0, 10, 0.0, -0.01, 1.0),  # negative wear
        (1.0, 0, 0.0, 0.0, 1.0),  # cycle_kwh == 0
        (1.0, -5, 0.0, 0.0, 1.0),  # cycle_kwh < 0
        (0.0, 10, 0.0, 0.0, 0.0),  # eta_charge == 0
        (0.0, 10, 0.0, 0.0, 1.01),  # eta_charge > 1
        (0.0, 10, 0.0, 0.0, -0.5),  # eta_charge < 0
    ],
)
def test_effective_hurdle_argument_errors(bad) -> None:
    with pytest.raises(ValueError, match="must"):
        effective_hurdle(*bad)


# Cheap night step, then a step with a load the battery can serve. Charging
# 1 AC kWh at 0.10 and discharging it (eta 0.95 x 0.95) saves ~0.9025 x 0.30.
IMP = [0.10, 0.30]


def _solve_trade(hurdle):
    n = 2
    return build_and_solve(
        Problem(
            steps=n,
            step_h=1.0,
            import_price=IMP,
            export_price=[0.0] * n,
            load_kwh=[0.0, 2.0],
            pv_kwh=[0.0] * n,
            battery=_bat(0.0),
            inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
            soc0_kwh=0.0,
            hurdle_eur_kwh=hurdle,
        )
    )


def test_trade_runs_above_the_hurdle_and_not_below() -> None:
    # gain per charged AC kWh: 0.95*0.95*... ~ 0.2707 - 0.10 = 0.17
    assert _solve_trade(0.10).charge_ac_kwh.sum() > 0.5
    assert _solve_trade(0.20).charge_ac_kwh.sum() == pytest.approx(0.0, abs=1e-6)


def _solve_spread(import_prices, wear, hurdle):
    n = 2
    return build_and_solve(
        Problem(
            steps=n,
            step_h=1.0,
            import_price=import_prices,
            export_price=[0.0] * n,
            load_kwh=[0.0, 2.0],
            pv_kwh=[0.0] * n,
            battery=_bat(wear),
            inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
            soc0_kwh=0.0,
            hurdle_eur_kwh=hurdle,
        )
    )


def _default_break_even(wear: float) -> tuple[float, float]:
    """Hurdle at the default options and the peak price where gain equals it."""
    bat = _bat(wear)
    eta = bat.bands[0].eta_charge
    hurdle = effective_hurdle(
        DEFAULT_MINIMUM_TRADE_GAIN_EUR,
        bat.usable_kwh,  # cycle_kwh, as the production caller passes it
        DEFAULT_GRID_CHARGE_MARGIN_EUR_PER_KWH,
        wear,
        eta,
    )
    p1 = 0.10
    # gain per charged AC kWh = eta^2 * p2 - p1 - eta * wear
    p2_be = (p1 + eta * wear + hurdle) / (eta * eta)
    return hurdle, p2_be


def test_default_margins_allow_charging_above_break_even() -> None:
    wear = 0.005
    hurdle, p2_be = _default_break_even(wear)
    assert hurdle > 0
    sol = _solve_spread([0.10, p2_be + 0.02], wear, hurdle)
    assert sol.charge_ac_kwh.sum() > 0.5


def test_default_margins_block_charging_below_break_even() -> None:
    wear = 0.005
    hurdle, p2_be = _default_break_even(wear)
    sol = _solve_spread([0.10, p2_be - 0.02], wear, hurdle)
    assert sol.charge_ac_kwh.sum() == pytest.approx(0.0, abs=1e-6)


def test_zero_hurdle_equals_no_margin_term() -> None:
    a, b = _solve_trade(0.0), _solve_trade(1e-12)
    assert np.allclose(a.charge_ac_kwh, b.charge_ac_kwh)
    assert a.objective == pytest.approx(b.objective, abs=1e-9)
    assert a.term_values["margin"] == 0.0


def test_pv_charging_carries_no_margin() -> None:
    # PV surplus is stored for a later load despite a huge hurdle.
    sol = build_and_solve(
        Problem(
            steps=2,
            step_h=1.0,
            import_price=[0.30, 0.30],
            export_price=[0.0, 0.0],
            load_kwh=[0.0, 1.5],
            pv_kwh=[2.0, 0.0],
            battery=_bat(0.0),
            inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
            soc0_kwh=0.0,
            hurdle_eur_kwh=5.0,
        )
    )
    assert sol.charge_ac_kwh[0] > 1.0
    assert sol.import_kwh[0] == pytest.approx(0.0, abs=1e-9)
    assert sol.term_values["margin"] == pytest.approx(0.0, abs=1e-9)


def test_margin_term_is_hurdle_times_grid_charge() -> None:
    sol = _solve_trade(0.10)
    assert sol.term_values["margin"] == pytest.approx(
        0.10 * sol.import_kwh[0], abs=1e-6
    )


# --- per-run net benefit gate (pure helpers) --------------------------------

from custom_components.alpha_ems_manager.ems.optimizer.margins import (  # noqa: E402
    charge_net_benefit_eur,
    charge_net_benefit_ok,
)

_WEAR = 0.0217
_ETA = 0.95


def _net(discharge_value: float) -> float:
    return charge_net_benefit_eur(2.3, 0.289, discharge_value, _WEAR, _ETA, _ETA)


def _value_for_net(target_eur: float) -> float:
    base = _net(0.0)
    per_value = 2.3 * _ETA * _ETA
    return (target_eur - base) / per_value


def test_zero_and_tiny_net_benefit_are_rejected_at_the_default() -> None:
    assert charge_net_benefit_eur(
        2.3, 0.289, _value_for_net(0.0), _WEAR, _ETA, _ETA
    ) == (pytest.approx(0.0, abs=1e-9))
    assert not charge_net_benefit_ok(0.0, 0.02)
    assert not charge_net_benefit_ok(0.003, 0.02)


def test_net_benefit_above_the_threshold_is_accepted() -> None:
    assert charge_net_benefit_ok(0.021, 0.02)
    assert charge_net_benefit_ok(0.02, 0.02)
    assert _net(_value_for_net(0.05)) == pytest.approx(0.05)
    assert charge_net_benefit_ok(_net(_value_for_net(0.05)), 0.02)


@pytest.mark.parametrize("net", [-1.0, 0.0, 0.003, 5.0])
def test_threshold_zero_accepts_every_charge(net: float) -> None:
    assert charge_net_benefit_ok(net, 0.0)


def test_wear_is_counted_once_like_effective_hurdle() -> None:
    free = charge_net_benefit_eur(1.0, 0.2, 0.4, 0.0, _ETA, _ETA)
    worn = charge_net_benefit_eur(1.0, 0.2, 0.4, _WEAR, _ETA, _ETA)
    # Exactly one wear charge per stored DC kWh, the same term effective_hurdle
    # subtracts per AC kWh charged.
    assert free - worn == pytest.approx(_WEAR * _ETA)
    assert effective_hurdle(0.0, 10.0, 0.1, _WEAR, _ETA) == pytest.approx(
        0.1 - _WEAR * _ETA
    )


def test_net_benefit_rejects_invalid_inputs() -> None:
    with pytest.raises(ValueError, match="efficiencies"):
        charge_net_benefit_eur(1.0, 0.2, 0.4, 0.0, 0.0, 0.9)
    with pytest.raises(ValueError, match="must be"):
        charge_net_benefit_eur(-1.0, 0.2, 0.4, 0.0, 0.9, 0.9)


def test_export_margin_is_a_single_max_never_summed_with_wear() -> None:
    from custom_components.alpha_ems_manager.ems.optimizer.margins import (
        effective_export_margin,
    )

    assert effective_export_margin(0.02, 0.0) == pytest.approx(0.02)
    assert effective_export_margin(0.02, 0.01) == pytest.approx(0.02)
    assert effective_export_margin(0.02, 0.03) == pytest.approx(0.03)
