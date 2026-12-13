"""Tests for outage mode selection."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.outage import modes as modes_mod
from custom_components.alpha_ems_manager.ems.outage.budget import Budget
from custom_components.alpha_ems_manager.ems.outage.const import (
    BALANCE_INTELLIGENT,
    BALANCE_MAX_AUTONOMY,
    BALANCE_MAX_COMFORT,
    OUTAGE_MODE_COMFORT,
    OUTAGE_MODE_NORMAL,
    OUTAGE_MODE_SAVING,
    OUTAGE_MODE_SURVIVAL,
    OUTAGE_MODE_VITAL,
)
from custom_components.alpha_ems_manager.ems.outage.context import DecisionContext
from custom_components.alpha_ems_manager.ems.outage.duration_model import (
    OutageDuration,
)
from custom_components.alpha_ems_manager.ems.outage.modes import (
    may_step_up,
    select_mode,
)

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
LOADS = {
    OUTAGE_MODE_NORMAL: 4.0,
    OUTAGE_MODE_COMFORT: 2.0,
    OUTAGE_MODE_SAVING: 1.0,
    OUTAGE_MODE_SURVIVAL: 0.4,
}
DUR = OutageDuration(4.0, 16.0, "unknown")


def budget(kwh):
    return Budget(battery_kwh=kwh, solar_credit_kwh=0.0, total_kwh=kwh)


def ctx(load=None):
    return DecisionContext(
        now=NOW,
        is_night=False,
        presence=True,
        indoor_temp_c=None,
        outdoor_temp_c=None,
        frost_risk=False,
        measured_load_kw=load,
        solar_forecast_kwh=None,
        announced_end=None,
    )


def run(
    kwh=20.0,
    profile=BALANCE_INTELLIGENT,
    mode=OUTAGE_MODE_NORMAL,
    mins=60.0,
    duration=DUR,
    loads=LOADS,
    context=None,
    now=NOW,
):
    return select_mode(
        budget=budget(kwh),
        duration=duration,
        loads_kw=loads,
        context=context,
        balance_profile=profile,
        current_mode=mode,
        minutes_in_mode=mins,
        now=now,
    )


def test_profiles_choose_differently():
    # 20 kWh: P50 (4.6 h) normal needs 18.4 -> fits; intelligent 8 h*1.15
    # comfort 18.4 fits; P90 18.4 h saving needs 18.4 fits.
    kwh = 12.0
    res = {}
    for p in (BALANCE_MAX_COMFORT, BALANCE_INTELLIGENT, BALANCE_MAX_AUTONOMY):
        mode = OUTAGE_MODE_NORMAL
        # walk down with elapsed dwell until stable
        for _ in range(6):
            mode = run(kwh=kwh, profile=p, mode=mode).mode
        res[p] = mode
    order = modes_mod.MODE_ORDER
    assert res[BALANCE_MAX_COMFORT] == OUTAGE_MODE_COMFORT
    assert res[BALANCE_MAX_AUTONOMY] == OUTAGE_MODE_SURVIVAL
    assert order.index(res[BALANCE_MAX_COMFORT]) < order.index(
        res[BALANCE_MAX_AUTONOMY]
    )
    assert (
        order.index(res[BALANCE_MAX_COMFORT])
        <= order.index(res[BALANCE_INTELLIGENT])
        <= order.index(res[BALANCE_MAX_AUTONOMY])
    )


def test_no_time_based_downscaling_over_six_hours():
    mode = OUTAGE_MODE_NORMAL
    for step in range(6 * 12):
        now = NOW + timedelta(minutes=5 * step)
        d = run(
            kwh=500.0, profile=BALANCE_MAX_AUTONOMY, mode=mode, mins=5.0 * step, now=now
        )
        assert d.mode == OUTAGE_MODE_NORMAL
        assert d.reason


def test_percentage_alone_does_not_decide():
    # Same energy, different load or duration -> different mode.
    a = run(kwh=10.0, profile=BALANCE_MAX_COMFORT).mode
    heavy = {k: v * 3 for k, v in LOADS.items()}
    b = run(kwh=10.0, profile=BALANCE_MAX_COMFORT, loads=heavy).mode
    c = run(
        kwh=10.0,
        profile=BALANCE_MAX_COMFORT,
        duration=OutageDuration(1.0, 3.0, "unknown"),
    ).mode
    assert len({a, b, c}) == 3


def test_measured_load_scales_expected_load():
    base = run(kwh=10.0, profile=BALANCE_MAX_COMFORT, mode=OUTAGE_MODE_COMFORT)
    high = run(
        kwh=10.0,
        profile=BALANCE_MAX_COMFORT,
        mode=OUTAGE_MODE_COMFORT,
        context=ctx(load=6.0),
    )
    assert base.mode == OUTAGE_MODE_COMFORT
    assert high.mode != OUTAGE_MODE_COMFORT


def test_dwell_prevents_flapping_and_steps_one_at_a_time():
    # normal does not fit P90 but fits P50 -> wait for dwell, then one step.
    kw = {"kwh": 20.0, "profile": BALANCE_MAX_AUTONOMY, "mode": OUTAGE_MODE_NORMAL}
    held = run(mins=5.0, **kw)
    assert held.mode == OUTAGE_MODE_NORMAL
    assert held.next_check_at == NOW + timedelta(minutes=15)
    stepped = run(mins=20.0, **kw)
    assert stepped.mode == OUTAGE_MODE_COMFORT


def test_p50_jump_bypasses_dwell_and_skips_steps():
    # 5 kWh: normal (18.4) and comfort (9.2) do not fit P50, saving does.
    d = run(
        kwh=5.0,
        profile=BALANCE_MAX_COMFORT,
        mode=OUTAGE_MODE_NORMAL,
        mins=0.0,
        duration=OutageDuration(4.0, 4.5, "unknown"),
    )
    assert d.mode == OUTAGE_MODE_SAVING


def test_hard_limit_bypasses_dwell():
    d = run(kwh=3.0, mode=OUTAGE_MODE_COMFORT, mins=0.0)
    assert d.mode == OUTAGE_MODE_VITAL
    assert "survival" in d.reason


def test_no_usable_energy_is_vital():
    d = run(kwh=0.0, mode=OUTAGE_MODE_SURVIVAL, mins=0.0)
    assert d.mode == OUTAGE_MODE_VITAL


def test_never_moves_up():
    d = run(kwh=500.0, mode=OUTAGE_MODE_SAVING)
    assert d.mode == OUTAGE_MODE_SAVING
    assert run(kwh=500.0, mode=OUTAGE_MODE_VITAL).mode == OUTAGE_MODE_VITAL


def test_missing_load_cannot_fit_and_bad_input_raises():
    d = run(kwh=500.0, loads={OUTAGE_MODE_NORMAL: 1.0})
    assert d.mode == OUTAGE_MODE_VITAL  # survival load unknown
    with pytest.raises(ValueError, match="unknown"):
        run(profile="nope")
    with pytest.raises(ValueError, match="unknown"):
        run(mode="nope")


@pytest.mark.parametrize("kwh", [0.0, 1.0, 5.0, 12.0, 30.0, 500.0])
@pytest.mark.parametrize("mode", modes_mod.MODE_ORDER)
@pytest.mark.parametrize("mins", [0.0, 30.0])
def test_reason_always_filled(kwh, mode, mins):
    d = run(kwh=kwh, mode=mode, mins=mins)
    assert d.reason.strip()
    assert d.mode in modes_mod.MODE_ORDER
    assert d.next_check_at > NOW


def up(
    kwh=40.0,
    solar=0.0,
    credit=None,
    mode=OUTAGE_MODE_SAVING,
    since=90.0,
    fit=90.0,
    **kw,
):
    return may_step_up(
        budget=Budget(battery_kwh=kwh, solar_credit_kwh=solar, total_kwh=kwh + solar),
        duration=DUR,
        loads_kw=LOADS,
        current_mode=mode,
        minutes_since_change=since,
        higher_fit_minutes=fit,
        now=NOW,
        solar_credit=credit,
        **kw,
    )


def test_step_up_after_stable_time_one_step_only():
    d = up(kwh=500.0)
    assert d.mode == OUTAGE_MODE_COMFORT  # one step, not NORMAL


def test_step_up_refused_when_fit_too_short_then_allowed():
    assert up(fit=59.0).mode == OUTAGE_MODE_SAVING
    assert up(since=59.0).mode == OUTAGE_MODE_SAVING
    assert up(fit=60.0).mode == OUTAGE_MODE_COMFORT


def test_step_up_needs_p90_with_margin():
    # comfort 2 kW * 16 h * 1.15 = 36.8 kWh
    assert up(kwh=36.7).mode == OUTAGE_MODE_SAVING
    assert up(kwh=36.8).mode == OUTAGE_MODE_COMFORT


def test_solar_never_steps_up_with_credit_zero():
    assert up(kwh=10.0, solar=100.0, credit=0.0).mode == OUTAGE_MODE_SAVING
    assert up(kwh=10.0, solar=100.0).mode == OUTAGE_MODE_SAVING
    assert up(kwh=10.0, solar=100.0, credit=0.5).mode == OUTAGE_MODE_COMFORT


def test_step_up_time_and_margin_are_injectable():
    assert up(fit=10.0, step_up_minutes=10.0).mode == OUTAGE_MODE_COMFORT
    assert up(fit=90.0, step_up_minutes=120.0).mode == OUTAGE_MODE_SAVING
    assert up(kwh=33.0, margin=0.0).mode == OUTAGE_MODE_COMFORT
    assert up(kwh=33.0, margin=0.15).mode == OUTAGE_MODE_SAVING


def test_step_up_edges():
    assert up(mode=OUTAGE_MODE_NORMAL, kwh=500.0).mode == OUTAGE_MODE_NORMAL
    with pytest.raises(ValueError, match="unknown outage mode"):
        up(mode="bogus")
