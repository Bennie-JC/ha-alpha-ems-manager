"""Six synthetic installation profiles for the learning-bound tests.

Every number is synthetic. The ranges come from public datasheets: hybrid
inverters 95-97.6 % per conversion, LFP visible round trip 0.95-0.99,
lead-acid 0.78-0.88. No installation data is used.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta

from custom_components.alpha_ems_manager.ems.forecast.battery_learn import (
    QuarterSample,
)

T0 = datetime(2030, 1, 1)
CAPACITY_KWH = 10.0
DT_H = 0.25
STANDBY_W = 30.0
CHARGE_PER_Q = 0.4
DAYS = 30


@dataclass(frozen=True)
class InstallationProfile:
    name: str
    profile_source: str  # registry | voltage_class | default
    eta_i: float  # inverter efficiency handed to estimate()
    eta_b_range: tuple[float, float]  # simulated visible battery part, low and high
    expected_ac: tuple[float, float]  # composed AC round trip
    ac_side_measured: bool = False  # the flows are AC-side (eta_i becomes 1.0)

    @property
    def eta_i_used(self) -> float:
        return 1.0 if self.ac_side_measured else self.eta_i


PROFILES: tuple[InstallationProfile, ...] = (
    InstallationProfile(
        "hv_lfp_hybrid", "voltage_class", 0.968, (0.97, 0.99), (0.90, 0.93)
    ),
    InstallationProfile(
        "48v_lfp_hybrid", "voltage_class", 0.96, (0.94, 0.99), (0.86, 0.92)
    ),
    InstallationProfile(
        "ac_coupled_ac_measured", "default", 0.95, (0.86, 0.89), (0.86, 0.89), True
    ),
    InstallationProfile("nmc_hybrid", "registry", 0.968, (0.95, 0.99), (0.89, 0.93)),
    InstallationProfile(
        "lead_acid_48v_hybrid", "voltage_class", 0.96, (0.79, 0.86), (0.72, 0.80)
    ),
    InstallationProfile(
        "unknown_lfp_like", "default", 0.95, (0.95, 0.95), (0.85, 0.87)
    ),
)


def generate_samples(eta_b: float, *, seed: int = 3) -> list[QuarterSample]:
    """Quarter samples of a battery with visible round trip ``eta_b`` and standby."""
    rng = random.Random(seed)
    s_b = math.sqrt(eta_b)
    stored_per_day = 10 * CHARGE_PER_Q * s_b - STANDBY_W / 1000 * 24
    dis_q = stored_per_day * s_b / 10
    soc = 0.5 * CAPACITY_KWH
    out = []
    for q in range(DAYS * 96):
        k = q % 96
        ch = CHARGE_PER_Q if 30 <= k < 40 else 0.0
        dis = dis_q if 70 <= k < 80 else 0.0
        soc += ch * s_b - dis / s_b - STANDBY_W / 1000 * DT_H
        out.append(
            QuarterSample(
                T0 + timedelta(minutes=15 * q),
                DT_H,
                soc + rng.gauss(0.0, 0.0005),
                ch,
                dis,
                ch == 0 and dis == 0,
            )
        )
    return out
