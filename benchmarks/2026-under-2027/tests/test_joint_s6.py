"""Joint strategy (battery + boiler LP of run_joint): grid limit, flex-off equality.

Synthetic, seeded data and the fictional example calibration only: no household
data and no learned values. The clock is never read (all inputs are arrays).
"""

from __future__ import annotations

import dataclasses
import random
import sys
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_BASE / "runners"))
sys.path.insert(0, str(_BASE / "scripts"))

import flex_loads as fl  # noqa: E402
import run_joint as rj  # noqa: E402
import strategies as st  # noqa: E402

EXAMPLE = _BASE / "config" / "calibration.example.json"
CAL = st.load_calibration(EXAMPLE)
SPEC = fl.load_flex_spec(EXAMPLE)
DAYS, QPD = 7, 96
N = DAYS * QPD
TOL = 1e-9


def week(seed: int = 7):
    """A seeded synthetic week: PV, house base load and tariffs per quarter.

    02:00-04:00 is a cheap window with a heavy house load, so an unconstrained
    optimum charges the battery on top of the load and exceeds a low grid limit.
    """
    rnd = random.Random(seed)
    pv, base, imp_p, exp_p = [], [], [], []
    for q in range(N):
        h = (q % QPD) / 4
        pv.append(0.4 * max(0.0, 1 - abs(h - 13) / 4) * (0.6 + 0.4 * rnd.random()))
        heavy = 2 <= h < 4
        base.append(1.0 if heavy else 0.12 + 0.05 * rnd.random())
        cheap = 2 <= h < 4 or 12 <= h < 15
        imp_p.append(0.08 if cheap else 0.30 + 0.05 * rnd.random())
        exp_p.append(0.05)
    return pv, base, imp_p, exp_p


def solve(cal, *, flex: bool, pv, base, imp_p, exp_p):
    draw = [0.25 if flex and 6 <= (q % QPD) / 4 < 8 else 0.0 for q in range(N)]
    weeks = [(list(range(N - 8, N)), SPEC.boiler.legionella_kwh, True)] if flex else []
    return rj.joint_lp(
        pv=pv,
        base=base,
        imp_p=imp_p,
        exp_p=exp_p,
        soc0=cal.start_soc_kwh,
        lo_soc=[cal.reserve_kwh] * N,
        cal=cal,
        spec=SPEC,
        tank0=SPEC.boiler.tank_start_frac * SPEC.boiler.capacity_kwh_th,
        tank_end=SPEC.boiler.tank_start_frac * SPEC.boiler.capacity_kwh_th,
        tank_on=[flex] * N,
        draw=draw,
        weeks=weeks,
        soc_terminal=("equal", None),
        tank_terminal="equal",
    )


def test_ac1_grid_draw_never_exceeds_the_house_limit_over_a_week():
    cal = dataclasses.replace(CAL, grid_limit_kw=3.0)  # 0.75 kWh per quarter
    cap = cal.grid_limit_kw * rj.DT
    pv, base, imp_p, exp_p = week()
    assert max(b - p for b, p in zip(base, pv, strict=True)) > cap  # limit binds
    sol = solve(cal, flex=True, pv=pv, base=base, imp_p=imp_p, exp_p=exp_p)
    assert max(sol["imp"]) <= cap + TOL
    # the limit is active: the cheap heavy window is served up to it, not beyond
    assert max(sol["imp"]) == pytest.approx(cap, abs=1e-6)
    # the flex loads actually ran in this scenario (the limit is shared with them)
    assert sum(sol["B"]) + sum(sol["L"]) > 0.5
    # per-quarter grid balance: import includes the boiler and legionella energy
    for t in range(N):
        bal = (
            sol["imp"][t]
            - sol["exp"][t]
            - sol["c"][t]
            + sol["d"][t]
            - sol["cur"][t]
            - sol["B"][t]
            - sol["L"][t]
        )
        assert bal == pytest.approx(base[t] - pv[t], abs=1e-6)


def test_ac2_flex_off_equals_the_battery_only_strategy():
    pv, base, imp_p, exp_p = week()
    # same SoC window and the grid limit slack, as in the battery-only reference
    sol = solve(CAL, flex=False, pv=pv, base=base, imp_p=imp_p, exp_p=exp_p)
    ref = st.perfect_foresight(base, pv, imp_p, exp_p, CAL)

    def cost(imp, exp, discharge):
        wear = CAL.wear_eur_per_dc_kwh / CAL.eff_discharge * sum(discharge)
        return (
            sum(i * p for i, p in zip(imp, imp_p, strict=True))
            - sum(e * p for e, p in zip(exp, exp_p, strict=True))
            + wear
        )

    got = cost(sol["imp"], sol["exp"], sol["d"])
    want = cost(ref.imp, ref.exp, ref.discharge)
    assert got == pytest.approx(want, abs=1e-6)
    # flex off: no boiler or legionella energy and an untouched tank
    assert sum(sol["B"]) == sum(sol["L"]) == sum(sol["K"]) == 0.0
    # same energy flows through the grid, within the LP tolerance
    assert sum(sol["imp"]) == pytest.approx(sum(ref.imp), abs=1e-4)
    assert sum(sol["exp"]) == pytest.approx(sum(ref.exp), abs=1e-4)
