"""Per-step arbitrage block: a flagged step gets the block treatment alone."""

from __future__ import annotations

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import Problem, build_and_solve

N = 6
IMPORT = [0.10, 0.50, 0.10, 0.50, 0.10, 0.50]


def _problem(**kw) -> Problem:
    base = {
        "steps": N,
        "step_h": 1.0,
        "import_price": IMPORT,
        "export_price": [p - 0.05 for p in IMPORT],
        "load_kwh": [0.0] * N,
        "pv_kwh": [0.0] * N,
        "battery": BatterySpec(
            capacity_kwh=10.0,
            min_soc_frac=0.1,
            max_soc_frac=0.9,
            bands=(EfficiencyBand(5.0, 1.0, 1.0),),
        ),
        "inverter": InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        "soc0_kwh": 1.0,
    }
    base.update(kw)
    return Problem(**base)


def _same(a, b) -> None:
    assert a.objective == pytest.approx(b.objective, abs=1e-9)
    for name in ("import_kwh", "export_kwh", "charge_ac_kwh", "soc_kwh"):
        np.testing.assert_allclose(getattr(a, name), getattr(b, name), atol=1e-7)


def test_mask_blocks_only_the_flagged_quarters() -> None:
    mask = (False, False, False, False, True, True)
    sol = build_and_solve(_problem(block_arbitrage_steps=mask))
    # Earlier quarters still arbitrage: grid charge and export happen.
    assert sol.charge_ac_kwh[:4].sum() > 1.0
    assert sol.export_kwh[:4].sum() > 1.0
    # Blocked quarters: no grid charge (no PV here) and no export.
    assert sol.charge_ac_kwh[4:].sum() == pytest.approx(0.0, abs=1e-9)
    assert sol.export_kwh[4:].sum() == pytest.approx(0.0, abs=1e-9)


def test_blocked_quarters_charge_from_pv_and_export_only_surplus() -> None:
    pv = [0.0, 0.0, 0.0, 0.0, 2.0, 2.0]
    mask = (False, False, False, False, True, True)
    sol = build_and_solve(_problem(pv_kwh=pv, block_arbitrage_steps=mask))
    assert np.all(sol.charge_ac_kwh[4:] <= sol.pv_used_kwh[4:] + 1e-7)
    assert np.all(sol.export_kwh[4:] <= sol.pv_used_kwh[4:] + 1e-7)


def test_all_true_mask_equals_the_global_block() -> None:
    pv = [0.0, 0.5, 0.0, 1.0, 0.0, 1.0]
    for extra in ({}, {"emergency_floor_frac": (0.5,) * N, "soc0_kwh": 3.0}):
        for rec in (0.0, 2.0):
            a = _problem(
                pv_kwh=pv, block_arbitrage=True, recovery_grid_charge_kwh=rec, **extra
            )
            b = _problem(
                pv_kwh=pv,
                block_arbitrage_steps=(True,) * N,
                recovery_grid_charge_kwh=rec,
                **extra,
            )
            _same(build_and_solve(a), build_and_solve(b))


def test_none_and_all_false_mask_equal_no_block() -> None:
    base = build_and_solve(_problem())
    _same(base, build_and_solve(_problem(block_arbitrage_steps=None)))
    _same(base, build_and_solve(_problem(block_arbitrage_steps=(False,) * N)))
    assert base.export_kwh.sum() > 1.0


def test_recovery_cap_counts_blocked_steps_only() -> None:
    # Floor 0.5 from step 2 on is reachable only with grid charging; the blocked
    # tail may take at most the recovery budget, the open head is uncapped.
    mask = (False, False, False, False, True, True)
    p = _problem(
        block_arbitrage_steps=mask,
        recovery_grid_charge_kwh=1.0,
        emergency_floor_frac=(0.1, 0.1, 0.1, 0.1, 0.6, 0.6),
        soc0_kwh=1.0,
    )
    sol = build_and_solve(p)
    assert sol.charge_ac_kwh[:4].sum() > 1.0 + 1e-6  # open head not capped
    assert sol.charge_ac_kwh[4:].sum() <= 1.0 + 1e-6  # blocked tail capped
    assert sol.export_kwh[4:].sum() == pytest.approx(0.0, abs=1e-9)


def test_recovery_charging_stays_possible_in_a_blocked_step() -> None:
    # Everything blocked except nothing: the reserve is recovered from the grid.
    p = _problem(
        block_arbitrage_steps=(False, True, True, True, True, True),
        recovery_grid_charge_kwh=2.0,
        emergency_floor_frac=(0.1, 0.5, 0.5, 0.5, 0.5, 0.5),
        soc0_kwh=3.0,
        export_price=[0.0] * N,
    )
    sol = build_and_solve(p)
    assert np.all(sol.soc_kwh[1:] >= 5.0 - 1e-6)
    assert sol.export_kwh.sum() == pytest.approx(0.0, abs=1e-9)


def test_mask_length_is_validated() -> None:
    with pytest.raises(ValueError, match="block_arbitrage_steps"):
        build_and_solve(_problem(block_arbitrage_steps=(True,) * (N - 1)))
