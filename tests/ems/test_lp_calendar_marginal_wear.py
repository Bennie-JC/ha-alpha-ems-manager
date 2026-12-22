"""The calendar-limited marginal wear value decides whether the LP cycles."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.insight.wear_exposure import (
    CPY_PRIOR_DAYS,
)
from custom_components.alpha_ems_manager.ems.optimizer import Problem, build_and_solve
from custom_components.alpha_ems_manager.ems.optimizer.wear_derivation import (
    CALENDAR_MIN_EVIDENCE_DAYS,
    resolve_wear_dc,
)

ETA = 0.887**0.5
CAPACITY = 22.692
SPREAD = 0.068
LOW = 0.30
OPTIONS = {
    "battery_investment_eur": 11000.0,
    "battery_subsidy_eur": 1250.0,
    "battery_expected_life_cycles": 10000,
}
N = 48


def _charged_kwh(wear: float) -> float:
    battery = BatterySpec(
        bands=(EfficiencyBand(5.0, ETA, ETA),),
        wear_eur_per_dc_kwh=wear,
        capacity_kwh=CAPACITY,
    )
    imp = [LOW] * 24 + [LOW + SPREAD] * 24
    problem = Problem(
        steps=N,
        step_h=0.5,
        import_price=imp,
        export_price=[0.0] * N,
        load_kwh=[0.0] * 24 + [1.0] * 24,
        pv_kwh=[0.0] * N,
        battery=battery,
        inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        soc0_kwh=0.2 * CAPACITY,
    )
    return float(build_and_solve(problem).charge_ac_kwh.sum())


def _wear(cpy_est: float | None, days: int | None = 30) -> tuple[float, float]:
    got = resolve_wear_dc(
        OPTIONS, CAPACITY, "system", ETA, ETA, None, cpy_est, evidence_days=days
    )
    return got.eur_per_dc_kwh, got.inputs["marginal_factor"]


def test_low_observed_use_makes_the_lp_charge_and_the_plain_average_does_not() -> None:
    wear_low, factor_low = _wear(260.0)
    wear_plain, factor_plain = _wear(1000.0)
    assert factor_low < 0.6
    assert factor_plain == 1.0
    assert wear_plain == pytest.approx(0.04297, abs=1e-4)
    assert _charged_kwh(wear_low) > 1.0
    assert _charged_kwh(wear_plain) == pytest.approx(0.0, abs=1e-6)


def test_too_few_evidence_days_still_use_the_blended_estimate() -> None:
    wear_short, factor_short = _wear(260.0, CALENDAR_MIN_EVIDENCE_DAYS - 11)
    wear_none, factor_none = _wear(260.0, None)
    wear_plain, factor_plain = _wear(1000.0)
    res = resolve_wear_dc(
        OPTIONS, CAPACITY, "system", ETA, ETA, None, 260.0, evidence_days=3
    )
    pace = res.inputs["warranty_cycles_per_year"]
    expected = max(res.inputs["marginal_wear_floor"], min(1.0, 260.0 / pace))
    assert factor_short == factor_none == pytest.approx(expected)
    assert factor_short < 0.6
    assert factor_plain == 1.0
    assert wear_short == wear_none < wear_plain


def test_enough_evidence_days_use_the_estimate_against_warranty_pace() -> None:
    res = resolve_wear_dc(
        OPTIONS, CAPACITY, "system", ETA, ETA, None, 260.0, evidence_days=14
    )
    # 10000 cycles over the default calendar years is the warranty pace.
    pace = res.inputs["expected_life_cycles"] / res.inputs["calendar_life_years"]
    assert res.inputs["warranty_cycles_per_year"] == pytest.approx(pace)
    expected = max(res.inputs["marginal_wear_floor"], min(1.0, 260.0 / pace))
    assert res.inputs["marginal_factor"] == pytest.approx(expected)
    assert res.inputs["cpy_est_applied"] == 260.0


def test_missing_estimate_with_enough_days_uses_the_prior() -> None:
    assert _wear(None, 400) == _wear(365.0, 400)
    assert _wear(None, 400)[1] < 1.0


def test_min_evidence_days_equal_the_exposure_prior_days() -> None:
    assert CALENDAR_MIN_EVIDENCE_DAYS == CPY_PRIOR_DAYS


def test_undiscounted_applied_and_stress_values_are_reported() -> None:
    res = resolve_wear_dc(
        OPTIONS, CAPACITY, "system", ETA, ETA, None, 260.0, evidence_days=30
    )
    assert res.inputs["undiscounted_eur_per_dc_kwh"] == pytest.approx(
        res.inputs["average_eur_per_dc_kwh"]
    )
    assert res.inputs["applied_eur_per_dc_kwh"] == res.eur_per_dc_kwh
    assert res.inputs["applied_eur_per_dc_kwh"] < res.inputs["stress_eur_per_dc_kwh"]
    assert res.inputs["evidence_days"] == 30
    # The stress case never depends on the measured estimate.
    other = resolve_wear_dc(
        OPTIONS, CAPACITY, "system", ETA, ETA, None, 3000.0, evidence_days=30
    )
    assert other.inputs["stress_eur_per_dc_kwh"] == res.inputs["stress_eur_per_dc_kwh"]
