"""Loss accounting of the learned round trip: every loss is counted exactly once.

round_trip = eta_i**2 * eta_b (AC to AC); standby stays the separate -P_sb*dt term;
the inverter's own idle consumption stays in the house-load residual.
Synthetic numbers only.
"""

from __future__ import annotations

import math
import random
from datetime import datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.forecast import battery_learn as bl
from custom_components.alpha_ems_manager.ems.forecast.battery_learn import (
    QuarterSample,
    estimate,
)
from tests.fixtures.installation_profiles import PROFILES, generate_samples

T0 = datetime(2030, 1, 1)
CAP = 10.0
DT_H = 0.25
ETA_I = 0.968
ETA_B = 0.98
STANDBY_W = 30.0
INVERTER_IDLE_W = 25.0  # hidden in the house-load residual, never an input
CHARGE_PER_Q = 0.4
DAYS = 30


def generate(
    eta_b: float = ETA_B,
    standby_w: float = STANDBY_W,
    battery_side: bool = True,
    eta_i: float = ETA_I,
    seed: int = 3,
):
    """Return (samples, ac_charge_kwh, ac_discharge_kwh, stored_change_kwh).

    The learner sees the battery-side flows (``battery_side``): conversion
    losses and the inverter idle power sit in the house load, not in the flows.
    The AC flows are the battery-side flows seen through the inverter.
    """
    rng = random.Random(seed)
    s_b = math.sqrt(eta_b)
    n_charge = n_discharge = 10
    stored_per_day = n_charge * CHARGE_PER_Q * s_b - standby_w / 1000 * 24
    dis_q = stored_per_day * s_b / n_discharge  # battery-side energy per quarter
    soc = 0.5 * CAP
    start = soc
    out = []
    ac_in = ac_out = 0.0
    for q in range(DAYS * 96):
        k = q % 96
        ch = CHARGE_PER_Q if 30 <= k < 40 else 0.0
        dis = dis_q if 70 <= k < 80 else 0.0
        soc += ch * s_b - dis / s_b - standby_w / 1000 * DT_H
        ac_in += ch / eta_i
        ac_out += dis * eta_i
        seen_ch, seen_dis = (ch, dis) if battery_side else (ch / eta_i, dis * eta_i)
        out.append(
            QuarterSample(
                T0 + timedelta(minutes=15 * q),
                DT_H,
                soc + rng.gauss(0.0, 0.0005),
                seen_ch,
                seen_dis,
                ch == 0 and dis == 0,
            )
        )
    return out, ac_in, ac_out, soc - start


def test_each_loss_is_counted_once_in_the_composed_round_trip():
    samples, *_ = generate()
    est = estimate(samples, CAP, inverter_efficiency=ETA_I)
    assert est.round_trip_visible == pytest.approx(ETA_B, abs=0.01)
    assert est.round_trip_visible < bl.ROUND_TRIP_VISIBLE_RANGE[1]  # not forced
    assert est.confidence["round_trip"] > 0.0
    assert est.standby_w == pytest.approx(STANDBY_W, abs=5.0)
    assert est.inverter_efficiency == ETA_I
    assert est.round_trip == pytest.approx(0.918, abs=0.005)
    # Not 0.918 * 0.968**2 (inverter twice) and not clamped to 0.97.
    assert est.round_trip != pytest.approx(0.97)
    assert est.round_trip > 0.9


def test_components_sum_to_the_composed_round_trip():
    samples, *_ = generate()
    est = estimate(samples, CAP, inverter_efficiency=ETA_I)
    assert est.round_trip == pytest.approx(
        est.inverter_efficiency**2 * est.round_trip_visible
    )
    # Per direction eta_i * sqrt(eta_b) equals sqrt(round_trip): the bridge's eta.
    assert est.charge_eff == pytest.approx(math.sqrt(est.round_trip), abs=0.01)
    assert est.discharge_eff == pytest.approx(math.sqrt(est.round_trip), abs=0.01)
    assert est.charge_eff == pytest.approx(ETA_I * math.sqrt(ETA_B), abs=0.01)


def test_energy_balance_closes_with_each_loss_counted_once():
    samples, ac_in, ac_out, stored_change = generate()
    est = estimate(samples, CAP, inverter_efficiency=ETA_I)
    eta = math.sqrt(est.round_trip)
    standby_kwh = est.standby_w / 1000 * DT_H * len(samples)
    # AC in -> stored (sqrt(rt)), AC out <- stored (/ sqrt(rt)), standby once.
    predicted = ac_in * eta - ac_out / eta - standby_kwh
    assert predicted == pytest.approx(stored_change, abs=0.02 * ac_in)
    # Adding the inverter idle again would break the closure.
    with_idle = predicted - INVERTER_IDLE_W / 1000 * DT_H * len(samples)
    assert abs(with_idle - stored_change) > 10 * abs(predicted - stored_change)


def test_ac_side_profile_has_no_inverter_part():
    samples, *_ = generate(eta_b=0.92, battery_side=False, eta_i=1.0)
    est = estimate(samples, CAP, inverter_efficiency=1.0)
    assert est.round_trip_visible == pytest.approx(0.92, abs=0.01)
    assert est.round_trip == pytest.approx(0.92, abs=0.01)
    assert est.round_trip == pytest.approx(est.round_trip_visible)


def test_default_inverter_efficiency_is_the_generic_value():
    samples, *_ = generate()
    est = estimate(samples, CAP)
    assert est.inverter_efficiency == bl.DEFAULT_INVERTER_EFFICIENCY == 0.95
    assert est.round_trip == pytest.approx(0.95**2 * est.round_trip_visible)


def test_standby_is_not_folded_into_the_efficiencies():
    low = estimate(generate(standby_w=10.0)[0], CAP, inverter_efficiency=ETA_I)
    high = estimate(generate(standby_w=60.0)[0], CAP, inverter_efficiency=ETA_I)
    assert low.standby_w == pytest.approx(10.0, abs=5.0)
    assert high.standby_w == pytest.approx(60.0, abs=5.0)
    assert low.round_trip_visible == pytest.approx(high.round_trip_visible, abs=0.01)


def test_one_way_efficiencies_are_clamped(monkeypatch):
    monkeypatch.setattr(bl, "CHARGE_EFF_RANGE", (0.97, 0.99))
    monkeypatch.setattr(bl, "DISCHARGE_EFF_RANGE", (0.85, 0.94))
    est = estimate(generate()[0], CAP, inverter_efficiency=ETA_I)
    # sqrt(0.918) = 0.958 lies below the charge floor and above the discharge cap.
    assert est.charge_eff == pytest.approx(0.97)
    assert est.discharge_eff == pytest.approx(0.94)


@pytest.mark.parametrize("profile", PROFILES, ids=lambda p: p.name)
@pytest.mark.parametrize("end", [0, 1], ids=["low", "high"])
def test_installation_profile_composes_inside_its_expected_ac_range(profile, end):
    eta_b = profile.eta_b_range[end]
    est = estimate(
        generate_samples(eta_b),
        CAP,
        profile.eta_i,
        inverter_profile_source=profile.profile_source,
    )
    assert est.rejected_reason is None
    assert est.confidence["round_trip"] > 0.0
    assert est.inverter_efficiency == profile.eta_i_used
    low, high = profile.expected_ac
    assert low - 0.01 <= est.round_trip <= high + 0.01
    assert bl.ROUND_TRIP_AC_RANGE[0] < est.round_trip < bl.ROUND_TRIP_AC_RANGE[1]
    assert est.charge_eff == pytest.approx(math.sqrt(est.round_trip), abs=0.01)


def test_lead_acid_on_a_known_hybrid_is_not_reclassified():
    profile = next(p for p in PROFILES if p.name == "lead_acid_48v_hybrid")
    est = estimate(
        generate_samples(0.80),
        CAP,
        profile.eta_i,
        inverter_profile_source="voltage_class",
    )
    assert est.round_trip_visible < bl.AC_SIDE_VISIBLE_BELOW
    assert est.inverter_efficiency == profile.eta_i != 1.0
    assert est.round_trip == pytest.approx(profile.eta_i**2 * 0.80, abs=0.01)


def test_raw_visible_at_or_above_the_bound_is_rejected():
    samples, *_ = generate(eta_b=1.2)
    est = estimate(samples, CAP, inverter_efficiency=ETA_I)
    assert est.round_trip_raw >= bl.ROUND_TRIP_VISIBLE_RANGE[1]
    assert est.confidence["round_trip"] == 0.0
