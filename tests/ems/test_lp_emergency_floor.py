"""Time-dependent emergency SoC floor in the LP (separate from the physical floor)."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from custom_components.alpha_ems_manager.const import CONF_EMERGENCY_RESERVE_ENABLED
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.emergency_reserve.runtime import (
    physical_floor_percent,
)
from custom_components.alpha_ems_manager.ems.optimizer import Problem, build_and_solve

CAP = 10.0


def _problem(**kw) -> Problem:
    base = {
        "steps": 6,
        "step_h": 1.0,
        # cheap early, expensive later: without a floor the LP discharges.
        "import_price": [0.05, 0.05, 0.05, 0.40, 0.40, 0.40],
        "export_price": [0.0] * 6,
        "load_kwh": [0.0, 0.0, 0.0, 1.0, 1.0, 1.0],
        "pv_kwh": [0.0] * 6,
        "battery": BatterySpec(
            capacity_kwh=CAP,
            min_soc_frac=0.1,
            max_soc_frac=0.9,
            bands=(EfficiencyBand(5.0, 0.95, 0.95),),
        ),
        "inverter": InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        "soc0_kwh": 5.0,
    }
    base.update(kw)
    return Problem(**base)


def test_floor_in_window_is_honoured_and_lp_charges_before() -> None:
    frac = (0.0, 0.0, 0.0, 0.8, 0.8, 0.8)
    sol = build_and_solve(_problem(emergency_floor_frac=frac))
    assert np.all(sol.soc_kwh[3:] >= 8.0 - 1e-6)
    assert sol.soc_kwh[2] > 5.0  # charged before the window
    assert sol.emergency_floor_capped is False
    assert sol.emergency_floor_kwh == pytest.approx((1.0, 1.0, 1.0, 8.0, 8.0, 8.0))
    assert sol.physical_floor_kwh == pytest.approx(1.0)


def test_unreachable_floor_is_capped_and_stays_feasible() -> None:
    p = _problem(
        emergency_floor_frac=(0.9,) * 6,
        soc0_kwh=1.0,
        battery=BatterySpec(
            capacity_kwh=CAP,
            min_soc_frac=0.1,
            max_soc_frac=0.9,
            bands=(EfficiencyBand(5.0, 0.95, 0.95),),
            max_charge_kw=1.0,
        ),
    )
    sol = build_and_solve(p)
    assert sol.emergency_floor_capped is True
    floors = sol.emergency_floor_kwh
    assert floors is not None
    assert floors[0] == pytest.approx(1.0)
    assert floors[1] == pytest.approx(1.95)
    assert np.all(sol.soc_kwh >= np.asarray(floors) - 1e-6)
    assert np.all(sol.soc_kwh >= 1.0 - 1e-9)


def test_pv_only_charging_limits_reach() -> None:
    p = _problem(
        emergency_floor_frac=(0.9,) * 6,
        soc0_kwh=1.0,
        allow_grid_charging=False,
    )
    sol = build_and_solve(p)
    assert sol.emergency_floor_capped is True
    assert sol.emergency_floor_kwh == pytest.approx((1.0,) * 6)


def test_wrong_length_raises() -> None:
    with pytest.raises(ValueError, match="emergency_floor_frac"):
        build_and_solve(_problem(emergency_floor_frac=(0.5, 0.5)))


def test_floor_above_max_soc_is_capped_to_max() -> None:
    sol = build_and_solve(_problem(emergency_floor_frac=(0.0, 0.0, 0.0, 2.0, 2.0, 2.0)))
    assert sol.emergency_floor_kwh is not None
    assert sol.emergency_floor_kwh[3] == pytest.approx(9.0)
    assert np.all(sol.soc_kwh[3:] >= 9.0 - 1e-6)
    assert sol.emergency_floor_capped is False


@pytest.mark.parametrize("frac", [None, (0.0,) * 6, (0.05,) * 6])
def test_off_or_ineffective_floor_matches_baseline(frac) -> None:
    base = build_and_solve(_problem())
    sol = build_and_solve(_problem(emergency_floor_frac=frac))
    assert sol.objective == pytest.approx(base.objective, abs=1e-9)
    assert np.allclose(sol.soc_kwh, base.soc_kwh, atol=1e-9)
    assert np.all(sol.soc_kwh >= 1.0 - 1e-9)


def test_pv_only_flagged_pre_window_step_caps_reach_to_pv() -> None:
    # Step 0 has 1 kWh PV and is flagged: only that can be charged there, so
    # the floor in the following step is capped to the reachable SoC.
    pv = [1.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    p = _problem(
        emergency_floor_frac=(0.0, 0.9, 0.9, 0.9, 0.9, 0.9),
        soc0_kwh=1.0,
        pv_kwh=pv,
        pv_only_charge=[True, False, False, False, False, False],
    )
    sol = build_and_solve(p)
    assert sol.emergency_floor_capped is True
    assert sol.emergency_floor_kwh[1] == pytest.approx(1.95)
    assert sol.charge_ac_kwh[0] <= sol.pv_used_kwh[0] + 1e-9
    assert np.all(sol.soc_kwh >= np.asarray(sol.emergency_floor_kwh) - 1e-6)
    free = build_and_solve(replace(p, pv_only_charge=None))
    assert free.emergency_floor_kwh[1] > sol.emergency_floor_kwh[1]


PROTECTED_PERCENT = 10.0


def _protected_problem(floors) -> Problem:
    # Reserve on, synthetic read-back cutoff 20 %: the read-back is no floor
    # input, the floor is the fixed 10 % protection, taken from the real helper
    # (the manual minimum is ignored).
    percent = physical_floor_percent(5.0, {CONF_EMERGENCY_RESERVE_ENABLED: True}, 20.0)
    assert percent == pytest.approx(PROTECTED_PERCENT)
    return _problem(
        emergency_floor_frac=floors,
        # Heavy late load: the LP drains the battery down to its floor.
        load_kwh=[0.0, 0.0, 0.0, 3.0, 3.0, 3.0],
        battery=BatterySpec(
            capacity_kwh=CAP,
            min_soc_frac=percent / 100.0,
            max_soc_frac=0.9,
            bands=(EfficiencyBand(5.0, 0.95, 0.95),),
        ),
    )


@pytest.mark.parametrize("floors", [None, (0.0,) * 6], ids=["none", "all-zero"])
def test_protection_floor_holds_without_reserve_floors(floors) -> None:
    sol = build_and_solve(_protected_problem(floors))
    assert sol.status == "Optimal"
    assert np.all(sol.soc_kwh >= PROTECTED_PERCENT / 100.0 * CAP - 1e-6)
    assert sol.soc_kwh.min() == pytest.approx(
        PROTECTED_PERCENT / 100.0 * CAP, abs=1e-6
    )  # floor binds
    assert sol.physical_floor_kwh == pytest.approx(PROTECTED_PERCENT / 100.0 * CAP)


@pytest.mark.parametrize("floors", [(), (0.0,) * 3, (0.0,)], ids=["empty", "3", "1"])
def test_short_floor_tuples_are_rejected_not_planned_below_the_floor(floors) -> None:
    # A tuple shorter than the horizon never produces a plan (the caller falls
    # back); it cannot silently drop the protection floor.
    with pytest.raises(ValueError, match="emergency_floor_frac"):
        build_and_solve(_protected_problem(floors))
