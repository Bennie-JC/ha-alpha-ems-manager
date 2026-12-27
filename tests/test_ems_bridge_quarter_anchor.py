"""Plan start anchored to the quarter-start SoC (option, default off)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems.optimizer import solve_plan

T0 = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
NOW = T0 + timedelta(minutes=13)
CAP = 10.0
LIVE = 4.92
QSTART = 5.04


def _fc(n: int, v: float) -> ForecastSeries:
    p = (v,) * n
    return ForecastSeries(T0, T0, 15, p, p, p)


def _snap(**kw) -> b.BridgeSnapshot:
    n = 192
    imp = [0.45 if (i // 4) % 24 >= 6 else 0.15 for i in range(n)]
    base = {
        "now": NOW,
        "soc_kwh": LIVE,
        "battery_capacity_kwh": CAP,
        "battery_min_soc_percent": 10.0,
        "battery_max_charge_kw": 5.0,
        "battery_max_discharge_kw": 5.0,
        "battery_round_trip_efficiency_percent": 81.0,
        "prices_start": T0,
        "import_prices": tuple(imp),
        "export_prices": tuple([0.05] * n),
        "market_prices": tuple([0.1] * n),
        "load_forecast": _fc(n, 0.3),
        "pv_forecast": _fc(n, 0.0),
        "wear_options": {"battery_investment_eur": 1e-6, "battery_subsidy_eur": 0.0},
    }
    base.update(kw)
    return b.BridgeSnapshot(**base)


def _on(**kw) -> b.BridgeSnapshot:
    kw.setdefault("quarter_start_soc_kwh", QSTART)
    return _snap(plan_quarter_start_soc_anchor=True, **kw)


def _build(snap):
    r = b.build_problem_inputs(snap)
    assert r.reason == "ok" and r.inputs is not None
    return r


def test_ac1_anchor_on_starts_row_zero_at_quarter_start():
    r = _build(_on())
    p = r.inputs.problem
    assert r.soc0_anchor == "quarter_start"
    assert p.soc0_kwh == pytest.approx(QSTART)
    assert r.inputs.soc_kwh == pytest.approx(QSTART)
    plan = solve_plan(p)
    assert plan.status == "Optimal"
    live_plan = solve_plan(_build(_snap()).inputs.problem)
    # Row 0 starts from the anchor: with the same flows its end SoC moves by the
    # same offset as the start does.
    s0, l0 = plan.steps[0], live_plan.steps[0]
    flow0 = (
        s0.charge_ac_kwh - l0.charge_ac_kwh + s0.discharge_ac_kwh - l0.discharge_ac_kwh
    )
    if abs(flow0) < 1e-9:
        assert s0.soc_kwh - l0.soc_kwh == pytest.approx(QSTART - LIVE, abs=1e-6)


def test_ac2_option_off_is_identical_to_no_anchor_fields():
    off = _build(_snap(quarter_start_soc_kwh=QSTART))
    ref = _build(_snap())
    assert off.soc0_anchor == "live"
    assert off.inputs.problem == ref.inputs.problem
    assert off.inputs.problem.soc0_kwh == pytest.approx(LIVE)
    a, c = solve_plan(off.inputs.problem), solve_plan(ref.inputs.problem)
    for x, y in zip(a.steps, c.steps, strict=True):
        assert (x.charge_ac_kwh, x.discharge_ac_kwh, x.soc_kwh) == (
            y.charge_ac_kwh,
            y.discharge_ac_kwh,
            y.soc_kwh,
        )
    assert off.inputs.problem.recovery_soc0_kwh == ref.inputs.problem.recovery_soc0_kwh


@pytest.mark.parametrize(
    "kw",
    [
        {"quarter_start_soc_kwh": None},
        {"quarter_start_soc_kwh": LIVE + 1.3},  # > 5 kW * 0.25 h
        {"quarter_start_soc_kwh": LIVE - 1.3},
        {"quarter_start_soc_kwh": float("nan")},
    ],
)
def test_ac3_fallback_to_live(kw):
    r = _build(_on(**kw))
    assert r.soc0_anchor == "fallback"
    assert r.inputs.problem.soc0_kwh == pytest.approx(LIVE)


def test_ac3_bound_is_inclusive():
    r = _build(_on(quarter_start_soc_kwh=LIVE + 1.25))
    assert r.soc0_anchor == "quarter_start"


@pytest.mark.parametrize(("chg", "dis"), [(0.0, 0.0), (None, None)])
def test_ac4_unknown_max_kw_falls_back(chg, dis):
    snap = _on(battery_max_charge_kw=chg, battery_max_discharge_kw=dis)
    r = b.build_problem_inputs(snap)
    if r.inputs is None:  # battery spec unusable: no problem at all
        assert r.soc0_anchor is None
        return
    assert r.soc0_anchor == "fallback"
    assert r.inputs.problem.soc0_kwh == pytest.approx(LIVE)


def test_ac4_bound_uses_the_larger_power_limit():
    r = _build(_on(battery_max_charge_kw=1.0, quarter_start_soc_kwh=LIVE + 1.0))
    assert r.soc0_anchor == "quarter_start"


def test_ac4_anchor_clamped_after_sanity_check():
    hi = CAP * 0.9  # max_soc_frac of the default battery spec
    r = _build(_on(soc_kwh=hi, quarter_start_soc_kwh=hi + 0.3))
    p = r.inputs.problem
    assert r.soc0_anchor == "quarter_start"
    assert p.soc0_kwh <= p.battery.capacity_kwh * p.battery.max_soc_frac + 1e-9
    r = _build(_on(soc_kwh=0.1, quarter_start_soc_kwh=-0.2))
    assert r.soc0_anchor == "quarter_start"
    assert r.inputs.problem.soc0_kwh == 0.0


def test_ac5_recovery_soc_stays_live():
    for snap in (
        _on(),
        _on(quarter_start_soc_kwh=None),
        _snap(quarter_start_soc_kwh=QSTART),
    ):
        p = _build(snap).inputs.problem
        assert p.recovery_soc0_kwh == pytest.approx(LIVE)
