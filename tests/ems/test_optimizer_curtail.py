"""Curtailment, export limit and penalised spill in the base LP."""

from __future__ import annotations

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import Problem, build_and_solve

DT = 0.25
N = 8
BAT = BatterySpec(bands=(EfficiencyBand(5.0, 0.95, 0.95),))
# Prohibitive wear: the battery never discharges, so only PV flows are tested.
INERT = BatterySpec(bands=(EfficiencyBand(5.0, 0.95, 0.95),), wear_eur_per_dc_kwh=5.0)


def _solve(curtail, pv, imp=0.3, exp=-0.1, load=0.0, ac=10.0, soc0=None, **kw):
    b = kw.pop("battery", BAT)
    n = len(pv)
    p = Problem(
        steps=n,
        step_h=DT,
        import_price=[imp] * n if np.isscalar(imp) else imp,
        export_price=[exp] * n,
        load_kwh=[load] * n if np.isscalar(load) else load,
        pv_kwh=pv,
        battery=b,
        inverter=InverterSpec(max_ac_kw=ac, curtail_supported=curtail),
        soc0_kwh=b.capacity_kwh * b.max_soc_frac if soc0 is None else soc0,
        **kw,
    )
    return build_and_solve(p), p


def _balance(s, p):
    lhs = np.asarray(p.load_kwh) + s.charge_ac_kwh + s.export_kwh + s.forced_spill_kwh
    rhs = s.import_kwh + s.pv_used_kwh + s.discharge_ac_kwh
    assert np.abs(lhs - rhs).max() < 1e-6
    assert np.abs(s.pv_used_kwh + s.curtailed_kwh - np.asarray(p.pv_kwh)).max() < 1e-6


def test_negative_price_curtails_when_supported() -> None:
    s, p = _solve(True, [1.0] * N, battery=INERT)  # full battery
    assert s.curtailed_kwh.sum() == pytest.approx(N * 1.0)
    assert s.export_kwh.sum() == pytest.approx(0.0, abs=1e-9)
    assert s.forced_spill_kwh.sum() == pytest.approx(0.0, abs=1e-9)
    _balance(s, p)


def test_unsupported_exports_at_negative_price_without_spill() -> None:
    s, p = _solve(False, [1.0] * N, battery=INERT)
    assert s.export_kwh.sum() == pytest.approx(N * 1.0)
    assert s.curtailed_kwh.sum() == 0.0
    assert s.forced_spill_kwh.sum() == pytest.approx(0.0, abs=1e-9)
    _balance(s, p)


def test_battery_absorbs_before_curtailing() -> None:
    # Load later at a high import price: stored kWh has value; room is limited.
    b = BAT
    room = b.capacity_kwh * b.max_soc_frac - 1.0
    imp = [0.3] * 4 + [0.6] * 4
    pv = [3.0] * 2 + [0.0] * 6
    load = [0.0] * 4 + [1.0] * 4
    s, p = _solve(True, pv, imp=imp, soc0=1.0, load=load)
    charged_dc = s.charge_ac_kwh[:2].sum() * 0.95
    assert charged_dc > 1.0
    # Curtailment only once the battery is full (or the AC limit binds).
    if s.curtailed_kwh.sum() > 1e-6:
        assert charged_dc == pytest.approx(min(room, 5.0 * DT * 2 * 0.95), rel=1e-3)
    _balance(s, p)


def test_max_export_respected() -> None:
    s, p = _solve(False, [1.0] * N, exp=0.1, max_export_kw=2.0, battery=INERT)
    assert s.export_kwh.max() <= 2.0 * DT + 1e-9
    # 1.0 kWh PV, 0.5 kWh export cap, full battery: rest is forced spill.
    assert s.forced_spill_kwh.sum() == pytest.approx(N * 0.5)
    _balance(s, p)


def test_max_export_with_curtailment_has_no_spill() -> None:
    s, p = _solve(True, [1.0] * N, exp=0.1, max_export_kw=2.0, battery=INERT)
    assert s.forced_spill_kwh.sum() == pytest.approx(0.0, abs=1e-9)
    assert s.curtailed_kwh.sum() == pytest.approx(N * 0.5)
    _balance(s, p)


def test_pv_above_ac_limit_spills_without_curtailment() -> None:
    pv = [0.0, 4.0, 1.0, 0.0]  # 10 kW AC limit = 2.5 kWh per step
    s, p = _solve(False, pv, exp=0.1, imp=0.3)
    assert s.status == "Optimal"
    assert s.forced_spill_kwh[1] == pytest.approx(1.5)
    assert s.forced_spill_kwh[[0, 2, 3]].sum() == pytest.approx(0.0, abs=1e-9)
    _balance(s, p)


def test_normal_case_has_zero_spill() -> None:
    s, p = _solve(False, [1.0] * N, exp=0.05, imp=0.3, load=0.2)
    assert s.forced_spill_kwh.sum() == pytest.approx(0.0, abs=1e-9)
    _balance(s, p)


def test_negative_max_export_rejected() -> None:
    with pytest.raises(ValueError, match="max_export_kw"):
        _solve(False, [1.0] * N, max_export_kw=-1.0)
