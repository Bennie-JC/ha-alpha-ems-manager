"""Base LP: energy balance, SoC dynamics, validation and solver errors."""

from __future__ import annotations

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    SolveError,
    build_and_solve,
)
from custom_components.alpha_ems_manager.ems.optimizer import model as model_mod

INV = InverterSpec(max_ac_kw=5.0, curtail_supported=False)
DT = 0.25


def _problem(n=96, imp=0.3, exp=0.0, load=0.0, pv=0.0, soc0=5.0, battery=None):
    def series(v):
        return list(v) if hasattr(v, "__len__") else [v] * n

    return Problem(
        steps=n,
        step_h=DT,
        import_price=series(imp),
        export_price=series(exp),
        load_kwh=series(load),
        pv_kwh=series(pv),
        battery=battery or BatterySpec(),
        inverter=INV,
        soc0_kwh=soc0,
    )


def test_balance_bounds_and_terms() -> None:
    n = 96
    imp = [0.1] * 32 + [0.2] * 32 + [0.4] * 32
    pv = [0.5 if 40 <= i < 56 else 0.0 for i in range(n)]
    p = _problem(n, imp=imp, exp=0.05, load=0.2, pv=pv, soc0=2.0)
    s = build_and_solve(p)
    lhs = p.load_kwh + s.charge_ac_kwh + s.export_kwh
    rhs = s.import_kwh + s.pv_used_kwh + s.discharge_ac_kwh
    assert np.max(np.abs(lhs - rhs)) < 1e-6
    b = p.battery
    assert s.soc_kwh.min() >= b.capacity_kwh * b.min_soc_frac - 1e-9
    assert s.soc_kwh.max() <= b.capacity_kwh * b.max_soc_frac + 1e-9
    assert sum(s.term_values.values()) == pytest.approx(s.objective, abs=1e-6)
    assert s.end_soc_kwh == s.soc_kwh[-1]


def test_standby_loss_per_step() -> None:
    b = BatterySpec(standby_kw=0.05)
    s = build_and_solve(_problem(8, exp=-0.01, soc0=5.0, battery=b))
    soc = np.concatenate([[5.0], s.soc_kwh])
    assert np.allclose(np.diff(soc), -0.0125, atol=1e-9)


def test_flat_prices_do_not_cycle() -> None:
    s = build_and_solve(_problem(imp=0.3, exp=0.0, load=0.1, soc0=5.0))
    assert s.charge_ac_kwh.sum() < 1e-9


def test_night_charge_evening_discharge() -> None:
    n = 96
    imp = [0.10 if i < 24 else 0.40 if 72 <= i < 88 else 0.25 for i in range(n)]
    load = [1.0 if 72 <= i < 88 else 0.0 for i in range(n)]
    b = BatterySpec()
    s = build_and_solve(
        _problem(n, imp=imp, load=load, soc0=b.capacity_kwh * 0.1, battery=b)
    )
    assert s.charge_ac_kwh[:24].sum() > 1.0
    assert s.discharge_ac_kwh[72:88].sum() > 1.0
    assert s.charge_ac_kwh[72:88].sum() < 1e-9


@pytest.mark.parametrize("soc0", [0.5, 9.9])
def test_soc0_outside_window(soc0: float) -> None:
    with pytest.raises(ValueError, match="soc0_kwh"):
        build_and_solve(_problem(soc0=soc0))


def test_wrong_series_length() -> None:
    p = _problem(10)
    bad = Problem(**{**p.__dict__, "load_kwh": [0.0] * 9})
    with pytest.raises(ValueError, match="length"):
        build_and_solve(bad)


def test_non_optimal_status_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(model_mod, "_model_status", lambda h: "Infeasible")
    with pytest.raises(SolveError):
        build_and_solve(_problem(4))
