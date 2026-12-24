"""Planned versus actual per EV charge session (pure, shadow)."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.ev.plan_compare import (
    MIN_SOC_GAIN_PCT,
    compare_session,
    session_actual_cost,
)
from custom_components.alpha_ems_manager.ems.ev.sessions import ChargeSession

START = datetime(2026, 12, 23, 23, 0)
END = START + timedelta(hours=6, minutes=10)
PLAN = {
    "kwh": 62.0,
    "avg_kw": 10.0,
    "max_kw": 11.0,
    "start": START.isoformat(),
    "end": (END + timedelta(minutes=20)).isoformat(),
    "duration_min": 380.0,
    "cost_eur": 12.50,
    "kwh_per_pct": 1.056,
    "kwh_per_pct_source": "learned",
    "plan_source": "side",
    "unknown_reason": None,
}


def _session(plan=PLAN, soc_a=20.0, soc_b=83.0, **kw) -> ChargeSession:
    base = {
        "plug_in": None,
        "run_end": END,
        "charging_min": 370.0,
        "soc_plug_in": soc_a,
        "soc_unplug": soc_b,
        "power_max_kw": 10.60,
        "plan": plan,
    }
    base.update(kw)
    return ChargeSession(START, 2, 23, 61.53, 10.6, "winter", **base)


def test_night_of_23_24_12_deltas() -> None:
    out = compare_session(_session(), actual_cost_eur=12.09)
    assert out["kwh"]["delta"] == pytest.approx(-0.47)
    assert out["max_kw"]["delta"] == pytest.approx(-0.40)
    assert out["cost_eur"]["delta"] == pytest.approx(-0.41)
    pct = out["kwh_per_pct"]
    assert pct["actual"] == pytest.approx(0.9767, abs=1e-3)
    assert pct["delta"] == pytest.approx(-0.079, abs=1e-3)
    assert pct["delta_pct"] == pytest.approx(-7.5, abs=0.1)
    assert out["end"]["delta"] == pytest.approx(-20.0)
    assert out["start"]["delta"] == 0.0
    assert out["duration_min"]["delta"] == pytest.approx(-10.0)


def test_max_kw_falls_back_to_peak_and_avg_to_kwh_over_hours() -> None:
    s = _session(power_max_kw=None)
    out = compare_session(s, actual_cost_eur=12.09)
    assert out["max_kw"]["actual"] == 10.6
    assert out["avg_kw"]["actual"] == pytest.approx(61.53 / (370 / 60))


def test_no_plan_gives_none_delta_with_reason_never_zero() -> None:
    out = compare_session(_session(plan=None), actual_cost_eur=12.09)
    for key, metric in out.items():
        assert metric["delta"] is None, key
        assert metric["reason"] == "no_plan", key


def test_plan_own_unknown_reason_is_passed_on() -> None:
    plan = {"kwh": 62.0, "unknown_reason": "no_price"}
    out = compare_session(_session(plan=plan), actual_cost_eur=None)
    assert out["cost_eur"]["delta"] is None
    assert out["cost_eur"]["reason"] == "no_price"
    assert out["kwh"]["delta"] == pytest.approx(-0.47)


def test_missing_actual_gives_no_actual() -> None:
    out = compare_session(
        _session(run_end=None, charging_min=None), actual_cost_eur=None
    )
    for key in ("end", "duration_min", "cost_eur", "avg_kw"):
        assert out[key]["delta"] is None, key
        assert out[key]["reason"] == "no_actual", key


def test_soc_gain_below_minimum_is_none_with_reason() -> None:
    assert MIN_SOC_GAIN_PCT == 10
    out = compare_session(_session(soc_a=20.0, soc_b=29.0), actual_cost_eur=12.09)
    pct = out["kwh_per_pct"]
    assert pct["actual"] is None and pct["delta"] is None
    assert pct["reason"] == "soc_gain_too_small"
    exact = compare_session(_session(soc_a=20.0, soc_b=30.0), actual_cost_eur=1.0)
    assert exact["kwh_per_pct"]["actual"] == pytest.approx(6.153)


def test_unknown_soc_is_no_actual() -> None:
    out = compare_session(_session(soc_a=None), actual_cost_eur=1.0)
    assert out["kwh_per_pct"]["reason"] == "no_actual"


def test_cost_basis_is_reported() -> None:
    out = compare_session(_session(), actual_cost_eur=12.09, cost_basis="weighted")
    assert out["cost_eur"]["cost_basis"] == "weighted"


def test_session_actual_cost_wrapper() -> None:
    s = _session(
        plan=None, quarter_kwh=(1.0, 3.0), run_end=START + timedelta(minutes=30)
    )
    prices = {START: 0.10, START + timedelta(minutes=15): 0.20}
    cost, basis = session_actual_cost(s, prices)
    assert cost == pytest.approx(0.10 * 1 + 0.20 * 3)
    assert basis == "weighted"
    assert session_actual_cost(s, None)[0] is None
    assert session_actual_cost(None, prices) == (None, None)
