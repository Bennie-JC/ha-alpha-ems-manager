"""Curtailment, export limit and penalised spill in the base LP."""

from __future__ import annotations

from dataclasses import replace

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
BAT = BatterySpec(capacity_kwh=10.0, bands=(EfficiencyBand(5.0, 0.95, 0.95),))
# Prohibitive wear: the battery never discharges, so only PV flows are tested.
INERT = BatterySpec(
    capacity_kwh=10.0, bands=(EfficiencyBand(5.0, 0.95, 0.95),), wear_eur_per_dc_kwh=5.0
)
# Long negative-price window: 24 quarters, window = steps 8..19 (invented values).
WIN_BAT = BatterySpec(
    capacity_kwh=5.0,
    bands=(EfficiencyBand(5.0, 0.95, 0.95),),
    wear_eur_per_dc_kwh=0.0,
)
WIN_N = 24
WIN = slice(8, 20)
WIN_CEILING = WIN_BAT.capacity_kwh * WIN_BAT.max_soc_frac


def _solve(curtail, pv, imp=0.3, exp=-0.1, load=0.0, ac=10.0, soc0=None, **kw):
    b = kw.pop("battery", BAT)
    n = len(pv)
    p = Problem(
        steps=n,
        step_h=DT,
        import_price=[imp] * n if np.isscalar(imp) else imp,
        export_price=[exp] * n if np.isscalar(exp) else exp,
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


def _window(inside, outside, n=WIN_N):
    return [inside if 8 <= i < 20 else outside for i in range(n)]


def _solve_window(curtail, **kw):
    """PV 3 kW, load 0.1 kWh/step, export -0.10 / import 0.05 inside the window."""
    return _solve(
        curtail,
        [0.75] * WIN_N,
        imp=_window(0.05, 0.30),
        exp=_window(-0.10, 0.05),
        load=0.1,
        soc0=1.0,
        battery=WIN_BAT,
        **kw,
    )


def test_negative_window_with_curtail_exports_nothing() -> None:
    s, p = _solve_window(True)
    assert s.export_kwh[WIN].sum() == pytest.approx(0.0, abs=1e-6)
    assert s.forced_spill_kwh.sum() == pytest.approx(0.0, abs=1e-6)
    pv = np.asarray(p.pv_kwh)
    assert (s.pv_used_kwh + s.curtailed_kwh).sum() == pytest.approx(pv.sum(), abs=1e-6)
    _balance(s, p)


def test_negative_window_without_curtail_exports_pv_surplus() -> None:
    s, p = _solve_window(False)
    assert s.curtailed_kwh.sum() == 0.0
    assert s.forced_spill_kwh.sum() == pytest.approx(0.0, abs=1e-6)
    # Without curtailment the LP burns surplus through simultaneous charge and
    # discharge (round-trip losses) at the negative export price, so the export
    # stays below the plain PV surplus minus the battery room. Pin only what holds.
    surplus = 12 * (0.75 - 0.1)
    assert 0.0 < s.export_kwh[WIN].sum() <= surplus + 1e-6
    assert s.export_kwh[WIN].sum() < surplus - (WIN_CEILING - 1.0) / 0.95
    _balance(s, p)


def test_negative_window_export_limit_spills_when_forced() -> None:
    s, p = _solve_window(False, max_export_kw=1.0)
    assert s.export_kwh.max() <= 1.0 * DT + 1e-6
    assert s.forced_spill_kwh.sum() > 0.0
    _balance(s, p)


def _negative_import_solve(soc0, battery=WIN_BAT):
    return _solve(
        False,
        [0.0] * WIN_N,
        imp=_window(-0.05, 0.30),
        exp=_window(-0.10, 0.05),
        soc0=soc0,
        battery=battery,
    )


def test_negative_import_price_is_absorbed() -> None:
    s, p = _negative_import_solve(1.0)
    assert s.soc_kwh[19] == pytest.approx(WIN_CEILING, abs=1e-4)
    gain = s.charge_ac_kwh[WIN].sum() * 0.95
    assert gain >= WIN_CEILING - 1.0 - 1e-4
    assert s.import_kwh[WIN].sum() > 0.0
    _balance(s, p)


def test_simultaneous_steps_inside_negative_window_only() -> None:
    # Full battery, zero wear: burning energy through the round-trip losses is
    # the only way to earn from the negative import price.
    s, p = _negative_import_solve(WIN_CEILING)
    # The relaxed solve burns energy inside the window; the final plan never
    # charges and discharges in one quarter and cannot beat the relaxed one.
    assert len(s.relaxed_simultaneous_steps) >= 1
    assert all(8 <= i < 20 for i in s.relaxed_simultaneous_steps)
    assert s.simultaneous_steps == ()
    assert s.relaxed_objective is not None and s.relaxed_objective <= s.objective + 1e-9
    assert s.import_kwh[WIN].sum() > 12 * 0.1
    _balance(s, p)
    # Wear on the throughput switches the burning off.
    worn = replace(WIN_BAT, wear_eur_per_dc_kwh=0.10)
    s2, _ = _negative_import_solve(WIN_CEILING, battery=worn)
    assert len(s2.relaxed_simultaneous_steps) == 0
    assert s2.simultaneous_steps == ()


def test_curtail_write_path_negative_feed_in_respects_export_limit() -> None:
    s, p = _solve(
        True,
        [1.0] * N,
        exp=-0.1,
        max_export_kw=2.0,
        battery=INERT,
        curtail_write_path=True,
    )
    assert (s.export_kwh <= p.max_export_kw * DT + 1e-6).all()
    assert (s.curtailed_kwh > 0).all()
    assert s.forced_spill_kwh.sum() == pytest.approx(0.0, abs=1e-6)


def test_curtail_write_path_respects_connection_capacity() -> None:
    s, p = _solve(
        True,
        [2.0] * N,
        exp=-0.1,
        ac=3.0,
        load=0.2,
        battery=INERT,
        curtail_write_path=True,
    )
    cap = p.inverter.max_ac_kw * DT
    assert (s.export_kwh <= cap + 1e-6).all()
    assert (s.import_kwh <= cap + 1e-6).all()
    assert s.curtailed_kwh.sum() > 0
