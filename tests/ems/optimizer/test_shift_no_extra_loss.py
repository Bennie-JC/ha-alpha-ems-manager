"""Shifting existing discharge in time carries no extra wear or loss (#3251).

Non-default efficiency (0.9 / 0.85) and wear (0.07 EUR per DC kWh), invented
prices. A battery that already holds energy delivers the same AC kWh whether
it discharges in the cheaper or the dearer quarter, so a pure shift gains
exactly ``price difference x delivered kWh``. Extra grid charging for the same
purpose carries the round-trip loss plus wear once.
"""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import Problem, build_and_solve
from custom_components.alpha_ems_manager.ems.optimizer.margins import (
    charge_gain_per_ac_kwh,
    charge_net_benefit_eur,
    effective_hurdle,
)
from custom_components.alpha_ems_manager.ems.optimizer.params import resolve_parameters

from ..integration.conftest import requires_solver

pytestmark = requires_solver

CAP, MIN_SOC = 10.0, 0.1
ETA_C, ETA_D, WEAR = 0.9, 0.85, 0.07
INV = InverterSpec(max_ac_kw=20.0, curtail_supported=False)


def _battery(wear: float = WEAR) -> BatterySpec:
    return BatterySpec(
        capacity_kwh=CAP,
        min_soc_frac=MIN_SOC,
        max_soc_frac=0.9,
        bands=(EfficiencyBand(20.0, ETA_C, ETA_D),),
        wear_eur_per_dc_kwh=wear,
    )


def _cost(prices, load, soc0, wear: float = WEAR):
    """Signed plan cost: import - export + wear (lower is better)."""
    n = len(prices)
    sol = build_and_solve(
        Problem(
            steps=n,
            step_h=0.25,
            import_price=list(prices),
            export_price=[0.0] * n,
            load_kwh=list(load),
            pv_kwh=[0.0] * n,
            battery=_battery(wear),
            inverter=INV,
            soc0_kwh=soc0,
        )
    )
    assert sol.status == "Optimal"
    return float(sol.objective), sol


# 1 kWh DC above the floor: 0.85 AC kWh deliverable, below the load and
# below the per-quarter power cap, so it fits in either quarter.
SOC0 = CAP * MIN_SOC + 1.0
DELIVERED_AC = 1.0 * ETA_D
LOAD = [3.0, 3.0]


def test_ac1_pure_shift_gains_price_difference_times_delivered() -> None:
    # Spread 0.04 is far below the round trip + wear: no extra charging pays,
    # so only the existing 1 kWh DC moves.
    flat, sol_flat = _cost([0.30, 0.30], LOAD, SOC0)
    shifted, sol_shift = _cost([0.30, 0.34], LOAD, SOC0)
    # Discharge sits in the dearer quarter (it saves 0.34 per AC kWh there).
    assert float(sol_shift.discharge_ac_kwh[1]) == pytest.approx(DELIVERED_AC)
    assert float(sol_shift.charge_ac_kwh.sum()) == pytest.approx(0.0, abs=1e-9)
    # Baseline cost rises by the load repriced, the shift saves 0.34 vs 0.30.
    base_delta = LOAD[1] * 0.04  # import of the second quarter gets dearer
    assert shifted - flat == pytest.approx(base_delta - DELIVERED_AC * 0.04, abs=1e-6)


@pytest.mark.parametrize("wear", [0.0, 0.03, 0.07])
def test_ac1_wear_is_the_same_wherever_the_discharge_sits(wear) -> None:
    # Same delivered kWh in the cheaper (flat) or dearer quarter: the wear part
    # is wear x DC kWh once, so the gain of the shift does not depend on wear.
    gains = []
    for w in (wear, 0.0):
        flat, _ = _cost([0.30, 0.30], LOAD, SOC0, w)
        shifted, _ = _cost([0.30, 0.34], LOAD, SOC0, w)
        gains.append(shifted - flat)
    assert gains[0] == pytest.approx(gains[1], abs=1e-6)


def test_ac2_extra_grid_charge_carries_round_trip_loss_plus_wear_once() -> None:
    cheap, dear, load = 0.10, 0.50, 0.9
    with_batt, sol = _cost([cheap, dear], [0.0, load], CAP * MIN_SOC)
    baseline = load * dear
    charged = float(sol.charge_ac_kwh.sum())
    assert charged == pytest.approx(load / (ETA_C * ETA_D), rel=1e-6)
    gain = baseline - with_batt
    per_kwh = charge_gain_per_ac_kwh(cheap, dear, ETA_C, ETA_D, WEAR)
    assert gain == pytest.approx(charged * per_kwh, rel=1e-6)
    # Wear exactly once: on the stored DC kWh, nothing on top.
    assert per_kwh == pytest.approx(
        dear * ETA_C * ETA_D - cheap - WEAR * ETA_C, abs=1e-12
    )
    assert gain == pytest.approx(
        charge_net_benefit_eur(charged, cheap, dear, WEAR, ETA_C, ETA_D), rel=1e-6
    )
    # Versus a lossless, wear-free ideal the cost is loss plus wear, once.
    ideal = load * (dear - cheap)
    assert ideal - gain > 0


def test_ac3_default_hurdle_adds_no_margin_to_a_pure_shift() -> None:
    p = resolve_parameters({})
    # A pure shift moves no grid-charged kWh: the net benefit of 0 charged kWh
    # is 0 whatever the prices, so no hurdle can bite on it.
    assert charge_net_benefit_eur(0.0, 0.3, 0.34, WEAR, ETA_C, ETA_D) == 0.0
    # With the default margins the hurdle never exceeds the wear it replaces,
    # and a charge whose gain is only the wear-free spread is not inflated.
    h = effective_hurdle(
        p["minimum_trade_gain"].value,
        CAP * 0.8,
        p["grid_charge_margin"].value,
        WEAR,
        ETA_C,
    )
    assert h == pytest.approx(max(0.0, 0.10 / (CAP * 0.8) - WEAR * ETA_C))
    # The LP adds no margin to a held/shifted kWh: margin_eur stays zero.
    _, sol = _cost([0.30, 0.34], LOAD, SOC0)
    assert sol.term_values["margin"] == pytest.approx(0.0, abs=1e-9)
