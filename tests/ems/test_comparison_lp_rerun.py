"""Per-contract LP re-run on a rolling horizon (invented synthetic series)."""

from __future__ import annotations

import math
from datetime import date

import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.assets.boiler_buffer import (
    BoilerBufferLoad,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.comparison import lp_rerun
from custom_components.alpha_ems_manager.ems.comparison.lp_rerun import (
    BOUND_NEAR_UPPER,
    BOUND_UPPER,
    STORED_ENERGY_PRICE_EUR_KWH,
    run_contract_lp,
    stored_energy_correction_eur,
)
from custom_components.alpha_ems_manager.ems.optimizer.solver import (
    highspy_available,
)
from custom_components.alpha_ems_manager.ems.optimizer.terminal import TerminalValue

pytestmark = pytest.mark.skipif(not highspy_available(), reason="highspy not installed")

DAY = 96
INV = InverterSpec(max_ac_kw=5.0, curtail_supported=False)
BAT = BatterySpec(
    capacity_kwh=10.0,
)


def _prices(days: int, low: float, high: float) -> list[float]:
    one = [
        low if (i // 4) < 6 else high if 17 <= (i // 4) < 21 else (low + high) / 2
        for i in range(DAY)
    ]
    return one * days


def _load(days: int) -> list[float]:
    return [0.1 + (0.2 if 17 <= (i // 4) < 21 else 0.0) for i in range(DAY)] * days


def _pv(days: int) -> list[float]:
    return [
        max(0.0, 0.4 * math.sin(math.pi * ((i // 4) - 6) / 12))
        if 6 <= i // 4 < 18
        else 0.0
        for i in range(DAY)
    ] * days


def _run(days=3, low=0.10, high=0.40, exp_frac=0.2, **kw):
    imp = _prices(days, low, high)
    exp = [p * exp_frac for p in imp]
    return run_contract_lp(imp, exp, _load(days), _pv(days), BAT, INV, 3.0, **kw)


def test_two_contracts_with_different_spreads_differ() -> None:
    narrow = _run(low=0.20, high=0.25)
    wide = _run(low=0.05, high=0.45)
    assert narrow.status == wide.status == "ok"
    assert narrow.objective_eur != pytest.approx(wide.objective_eur)
    charge = lambda r: tuple(round(s.charge_ac_kwh, 6) for s in r.steps)  # noqa: E731
    assert charge(narrow) != charge(wide)


def test_exports_above_imports_are_clamped_and_counted() -> None:
    n = DAY
    imp = [0.2] * n
    exp = [0.3 if i < 10 else 0.1 for i in range(n)]
    res = run_contract_lp(imp, exp, [0.1] * n, [0.0] * n, BAT, INV, 3.0)
    assert res.clamped_steps == 10
    assert all(s.export_kwh >= 0 for s in res.steps)


def test_soc_is_carried_across_window_boundaries() -> None:
    res = _run(days=3)
    assert res.windows == 3
    assert res.window_start_soc_kwh[0] == 3.0
    for prev_end, nxt_start in zip(
        res.window_end_soc_kwh[:-1], res.window_start_soc_kwh[1:], strict=True
    ):
        assert nxt_start == prev_end
    assert res.end_soc_kwh == res.window_end_soc_kwh[-1]
    assert [s.step for s in res.steps] == list(range(3 * DAY))


def test_result_reports_end_soc_objective_and_fixed_price_correction() -> None:
    tv = TerminalValue.constant(BAT.usable_kwh, 0.2)
    res = _run(days=2, terminal=tv)
    assert res.end_soc_kwh > 0
    assert res.objective_eur != 0.0
    expected = (res.objective_eur - res.terminal_eur) - (
        res.end_soc_kwh - 3.0
    ) * STORED_ENERGY_PRICE_EUR_KWH
    assert res.corrected_objective_eur == pytest.approx(expected)
    assert stored_energy_correction_eur(2.0, 5.0, 0.1) == pytest.approx(0.3)
    assert STORED_ENERGY_PRICE_EUR_KWH == 0.10


def test_netting_rules_set_the_approximation_flag() -> None:
    assert _run(days=1, start_date=date(2026, 6, 1)).approximation is True
    assert _run(days=1, start_date=date(2027, 6, 1)).approximation is False
    assert _run(days=1).approximation is False
    assert "approximation" in _run(days=1, start_date=date(2026, 6, 1)).note
    assert _run(days=1).bound == BOUND_NEAR_UPPER
    assert _run(days=1, same_physics=True).bound == BOUND_UPPER


def test_without_solver_returns_unavailable_and_does_not_raise(monkeypatch) -> None:
    def boom(*a, **k):
        raise AssertionError("solver must not be called")

    monkeypatch.setattr(lp_rerun, "highspy_available", lambda: False)
    monkeypatch.setattr(lp_rerun, "solve_plan", boom)
    res = _run(days=1, start_date=date(2026, 1, 1))
    assert res.status == "unavailable"
    assert res.reason == "solver_unavailable"
    assert res.steps == ()
    assert res.approximation is True


def test_no_run_builds_one_huge_problem(monkeypatch) -> None:
    sizes: list[int] = []
    real = lp_rerun.solve_plan

    def spy(problem, **kw):
        sizes.append(problem.steps)
        return real(problem, **kw)

    monkeypatch.setattr(lp_rerun, "solve_plan", spy)
    days = 4
    res = _run(days=days, window_steps=DAY)
    assert sizes and max(sizes) == DAY < days * DAY
    assert res.max_window_steps == DAY
    assert res.windows == days


def test_series_length_mismatch_and_bad_window_raise() -> None:
    with pytest.raises(ValueError, match="same length"):
        run_contract_lp([0.2] * 4, [0.1] * 3, [0.0] * 4, [0.0] * 4, BAT, INV, 3.0)
    with pytest.raises(ValueError, match="window_steps"):
        _run(days=1, window_steps=0)


def test_last_window_may_be_shorter() -> None:
    res = _run(days=1, window_steps=40)
    assert res.windows == 3
    assert res.max_window_steps == 40
    assert len(res.steps) == DAY


def _boiler(lo: int, hi: int) -> BoilerBufferLoad:
    n = hi - lo
    return BoilerBufferLoad(
        steps=n,
        step_hours=0.25,
        power_max_kw=2.0,
        volume_l=200.0,
        t_min_c=40.0,
        t_max_c=65.0,
        start_temp_c=50.0,
        loss_per_step=0.001,
        t_amb_c=(15.0,) * n,
        draw_kwh_th=(0.05,) * n,
    )


def test_flexible_load_factory_adds_cost_and_energy() -> None:
    base = _run(days=2)
    with_boiler = _run(days=2, load_factories=[_boiler])
    assert with_boiler.status == "ok"
    assert base.load_kwh == {}
    assert with_boiler.load_kwh["boiler_buffer"] > 0
    assert with_boiler.objective_eur >= base.objective_eur


def test_load_factory_is_called_per_window() -> None:
    calls: list[tuple[int, int]] = []

    def factory(lo: int, hi: int) -> BoilerBufferLoad:
        calls.append((lo, hi))
        return _boiler(lo, hi)

    _run(days=2, window_steps=48, load_factories=[factory])
    assert calls == [(0, 48), (48, 96), (96, 144), (144, 192)]


def test_unavailable_solver_calls_no_load_factory(monkeypatch) -> None:
    monkeypatch.setattr(lp_rerun, "highspy_available", lambda: False)

    def factory(lo, hi):
        raise AssertionError("factory must not be called")

    res = _run(days=1, load_factories=[factory])
    assert res.status == "unavailable"
    assert res.load_kwh == {}
