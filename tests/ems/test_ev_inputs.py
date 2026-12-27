"""EV inputs bridge: options and charger state to an EvCharger (pure)."""

from __future__ import annotations

import ast
from dataclasses import replace
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.planner import ev_inputs
from custom_components.alpha_ems_manager.ems.planner.ev_inputs import (
    EvState,
    departure_step,
    ev_spec_from_state,
)

TZ = ZoneInfo("Europe/Amsterdam")
NOW = datetime(2027, 1, 5, 10, 7, tzinfo=TZ)
OPTS = {
    # The charge stop bound is off here: these tests pin the pre-bound planning.
    "ev_charge_stop_time": "",
    "ev_planning_enabled": True,
    "ev_departure_time": "17:00:00",
    "ev_required_energy_kwh": 10.0,
    "ev_power_min_w": 1400.0,
    "ev_power_max_w": 7000.0,
}


def test_option_keys_match_const_names():
    src = (Path(ev_inputs.__file__).parents[2] / "const.py").read_text()
    for key in (
        ev_inputs.KEY_ENABLED,
        ev_inputs.KEY_DEPARTURE,
        ev_inputs.KEY_REQUIRED_KWH,
        ev_inputs.KEY_POWER_MIN_W,
        ev_inputs.KEY_POWER_MAX_W,
    ):
        assert f'= "{key}"' in src


def test_disabled_gives_no_ev():
    r = ev_spec_from_state({**OPTS, "ev_planning_enabled": False}, EvState(True), NOW)
    assert (r.spec, r.reason) == (None, "disabled")
    assert ev_spec_from_state({}, EvState(True), NOW).reason == "disabled"


def test_unknown_state_is_no_ev_not_zero():
    for state in (None, EvState(None)):
        r = ev_spec_from_state(OPTS, state, NOW)
        assert (r.spec, r.reason) == (None, "state_unknown")


def test_not_connected():
    r = ev_spec_from_state(OPTS, EvState(False), NOW)
    assert (r.spec, r.reason) == (None, "not_connected")


def test_connected_uses_option_values():
    r = ev_spec_from_state(OPTS, EvState(True), NOW)
    assert r.reason is None
    s = r.spec
    assert s.plugged_in and s.required_kwh == 10.0
    assert (s.power_min_kw, s.power_max_kw) == (1.4, 7.0)
    # 10:07 -> quarter 10:00; 17:00 is 28 quarters later.
    assert s.departure_step == 28 and s.steps == 96


def test_invalid_options_are_unknown_not_an_error():
    for bad in ({"ev_power_max_w": "x"}, {"ev_required_energy_kwh": None}):
        r = ev_spec_from_state({**OPTS, **bad}, EvState(True), NOW)
        assert (r.spec, r.reason) == (None, "state_unknown")


def test_departure_before_now_resolves_to_tomorrow():
    # 10:00 quarter -> 07:00 next day is 21 h = 84 quarters
    assert departure_step(NOW, time(7, 0), 200) == 84


def test_departure_across_dst_change():
    # 2027-03-27 20:00 CET, clocks go forward on the 28th: 07:00 CEST next day
    # is 10 real hours away, not 11.
    now = datetime(2027, 3, 27, 20, 0, tzinfo=TZ)
    assert departure_step(now, time(7, 0), 200) == 10 * 4
    # Autumn: 2027-10-30 20:00 CEST, 07:00 CET next day is 12 real hours.
    now = datetime(2027, 10, 30, 20, 0, tzinfo=TZ)
    assert departure_step(now, time(7, 0), 200) == 12 * 4


def test_departure_is_clamped_to_the_horizon():
    r = ev_spec_from_state(
        {**OPTS, "ev_departure_time": "09:00:00"}, EvState(True), NOW, steps=48
    )
    assert r.spec.departure_step == 48


def test_required_above_reachable_is_capped_not_an_error():
    opts = {**OPTS, "ev_required_energy_kwh": 100.0}
    r = ev_spec_from_state(opts, EvState(True), NOW)
    assert r.reason == "capped" and r.spec is not None
    assert r.spec.target_kwh == r.spec.reachable_kwh < 100.0


def test_module_imports_no_homeassistant():
    tree = ast.parse(Path(ev_inputs.__file__).read_text())
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        assert not any(n.startswith("homeassistant") for n in names)


SOC_OPTS = {
    **OPTS,
    "ev_soc_entity": "sensor.soc",
    "ev_battery_kwh": 50.0,
    "ev_target_soc": 0.8,
    "ev_min_soc": 0.3,
    "ev_charge_efficiency": 1.0,
}


def test_valid_soc_drives_need_min_and_soft_target():
    r = ev_spec_from_state(SOC_OPTS, EvState(True, soc=20.0, soc_health="ok"), NOW)
    s = r.spec
    assert r.reason is None and r.source == "soc"
    assert s.soft_target_kwh == pytest.approx(30.0)  # (0.8 - 0.2) * 50
    assert s.min_kwh == pytest.approx(5.0)  # (0.3 - 0.2) * 50
    assert s.shortfall_cost_eur_per_kwh > 0


def test_stale_soc_uses_manual_need_with_visible_reason():
    opts = {**SOC_OPTS, "ev_manual_kwh": 12.0}
    r = ev_spec_from_state(opts, EvState(True, soc=None, soc_health="stale"), NOW)
    assert r.reason == "soc_stale" and r.source == "manual_kwh"
    assert r.spec.soft_target_kwh == pytest.approx(12.0)
    assert r.spec.min_kwh == 0.0


def test_stale_or_implausible_soc_without_fallback_is_no_ev_load():
    for health, reason in (
        ("stale", "soc_stale"),
        ("implausible", "soc_implausible"),
        ("unavailable", "soc_unavailable"),
    ):
        r = ev_spec_from_state(SOC_OPTS, EvState(True, soc_health=health), NOW)
        assert (r.spec, r.reason) == (None, reason)


def test_valid_soc_wins_over_manual_need():
    opts = {**SOC_OPTS, "ev_manual_kwh": 12.0}
    r = ev_spec_from_state(opts, EvState(True, soc=20.0, soc_health="ok"), NOW)
    assert r.source == "soc" and r.spec.soft_target_kwh == pytest.approx(30.0)


def test_unknown_cable_is_no_ev_load_even_with_valid_soc():
    r = ev_spec_from_state(SOC_OPTS, EvState(None, soc=20.0, soc_health="ok"), NOW)
    assert (r.spec, r.reason) == (None, "state_unknown")


def test_weekday_departure_beats_the_legacy_default():
    # NOW is a Tuesday (weekday 1) 10:07; legacy 17:00, Tuesday 12:00.
    opts = {**OPTS, "ev_departure_tue": "12:00:00"}
    assert ev_spec_from_state(opts, EvState(True), NOW).spec.departure_step == 8
    assert ev_spec_from_state(OPTS, EvState(True), NOW).spec.departure_step == 28


def test_legacy_options_keep_the_fixed_need():
    r = ev_spec_from_state(OPTS, EvState(True), NOW)
    assert r.source is None and r.spec.soft_target_kwh is None
    assert r.spec.required_kwh == 10.0


def test_legacy_need_is_capped_by_the_import_limit():
    opts = {**OPTS, "ev_grid_import_limit_kw": 1.0}
    r = ev_spec_from_state(opts, EvState(True), NOW)
    assert r.reason == "capped_by_import_limit"
    assert r.spec.required_kwh == pytest.approx(0.9 * 28 * 0.25)


def test_charger_power_kw_default_is_six_amps_three_phases():
    assert ev_inputs.charger_power_kw() == pytest.approx(4.14)
    assert ev_inputs.charger_power_kw(6, 3, 230) == pytest.approx(4.14)


@pytest.mark.parametrize(
    ("amps", "phases", "volts", "kw"),
    [(6, 1, 230, 1.38), (10, 3, 230, 6.9), (6, 3, 240, 4.32), (0, 3, 230, 0.0)],
)
def test_charger_power_kw_scales(amps, phases, volts, kw):
    assert ev_inputs.charger_power_kw(amps, phases, volts) == pytest.approx(kw)


def test_delivered_energy_is_subtracted_from_the_need_never_below_zero():
    def soft(delivered):
        state = EvState(True, soc=20.0, soc_health="ok", delivered_kwh=delivered)
        return ev_spec_from_state(SOC_OPTS, state, NOW).spec

    assert soft(0.0).soft_target_kwh == pytest.approx(30.0)
    assert soft(4.0).soft_target_kwh == pytest.approx(26.0)
    assert soft(500.0).soft_target_kwh == 0.0


def test_delivered_energy_is_taken_off_before_the_charge_efficiency():
    opts = {**SOC_OPTS, "ev_charge_efficiency": 0.9}
    state = EvState(True, soc=20.0, soc_health="ok")
    base = ev_spec_from_state(opts, state, NOW).spec
    part = ev_spec_from_state(opts, replace(state, delivered_kwh=5.0), NOW).spec
    assert base.soft_target_kwh - part.soft_target_kwh == pytest.approx(5.0 * 0.9)


def test_charge_now_is_independent_of_charging_now():
    a = ev_spec_from_state(OPTS, EvState(True, charge_now=True), NOW).spec
    b = ev_spec_from_state(
        OPTS, EvState(True, charge_now=True, charging_now=True), NOW
    ).spec
    assert a == b


WIN = {**OPTS, "ev_window_start": "22:00:00", "ev_window_end": "06:00:00"}


def _allowed(spec):
    return [spec._charging_allowed(t) for t in range(spec.steps)]


def test_window_steps_outside_have_zero_power_bound():
    now = datetime(2027, 1, 5, 8, 0, tzinfo=TZ)
    opts = {
        **OPTS,
        "ev_departure_time": "23:00:00",
        "ev_window_start": "20:00:00",
        "ev_window_end": "22:00:00",
    }
    r = ev_spec_from_state(opts, EvState(True), now)
    assert r.window_source == "option"
    bounds = r.spec.bounds(r.spec.steps)
    for t in range(r.spec.steps):
        local = (
            now.astimezone(ev_inputs.UTC) + t * ev_inputs.timedelta(minutes=15)
        ).astimezone(TZ)
        inside = time(20) <= local.time() < time(22) and local.date() == now.date()
        assert (bounds[t][1] > 0) == inside, t
    assert sum(1 for b in bounds if b[1] > 0) == 8


def test_window_past_midnight():
    now = datetime(2027, 1, 5, 21, 0, tzinfo=TZ)
    opts = {**WIN, "ev_departure_time": "07:00:00"}
    r = ev_spec_from_state(opts, EvState(True), now)
    allowed = _allowed(r.spec)
    # 21:00-22:00 outside, 22:00-06:00 inside (32 steps), 06:00-07:00 outside.
    assert allowed[:4] == [False] * 4
    assert allowed[4:36] == [True] * 32
    assert not any(allowed[36:])


def test_window_on_dst_change_day_uses_local_wall_time():
    # 2027-03-28: clocks go 02:00 -> 03:00; the 22:00-06:00 night has 7 real hours.
    now = datetime(2027, 3, 27, 22, 0, tzinfo=TZ)
    opts = {**WIN, "ev_departure_time": "08:00:00"}
    r = ev_spec_from_state(opts, EvState(True), now)
    assert sum(_allowed(r.spec)) == 28
    # Autumn change (2027-10-31): 25-hour day, 9 real hours inside the window.
    now = datetime(2027, 10, 30, 22, 0, tzinfo=TZ)
    r = ev_spec_from_state(opts, EvState(True), now)
    assert sum(_allowed(r.spec)) == 36


def test_window_unset_or_single_bound_changes_nothing():
    base = ev_spec_from_state(OPTS, EvState(True), NOW)
    assert base.window_source == "none"
    for extra in (
        {"ev_window_start": "22:00:00"},
        {"ev_window_end": "06:00:00"},
        {"ev_window_start": "06:00:00", "ev_window_end": "06:00:00"},
        {"ev_window_start": "junk", "ev_window_end": "06:00:00"},
    ):
        r = ev_spec_from_state({**OPTS, **extra}, EvState(True), NOW)
        assert r.window_source == "none"
        assert r.spec == base.spec


def test_window_with_too_little_room_is_capped():
    now = datetime(2027, 1, 5, 8, 0, tzinfo=TZ)
    opts = {**OPTS, "ev_window_start": "12:00:00", "ev_window_end": "12:30:00"}
    r = ev_spec_from_state(opts, EvState(True), now)
    assert r.reason == "capped" and r.window_source == "option"


FALLBACK_OPTS = {
    **SOC_OPTS,
    "ev_unknown_soc_min_target": 0.5,
    "ev_unknown_soc_wait_min": 30.0,
}


def _since(minutes):
    return NOW - timedelta(minutes=minutes)


def test_fallback_off_keeps_soc_stale_no_plan():
    st = EvState(True, soc_health="stale", connected_since=_since(600))
    r = ev_spec_from_state(SOC_OPTS, st, NOW)
    assert (r.spec, r.reason) == (None, "soc_stale")


def test_fallback_waits_after_plug_in():
    st = EvState(True, soc_health="stale", connected_since=_since(10))
    r = ev_spec_from_state(FALLBACK_OPTS, st, NOW)
    assert (r.spec, r.reason) == (None, "soc_stale")
    r = ev_spec_from_state(FALLBACK_OPTS, EvState(True, soc_health="stale"), NOW)
    assert (r.spec, r.reason) == (None, "soc_stale")


def test_fresh_soc_after_plug_in_uses_normal_plan():
    st = EvState(True, soc=20.0, soc_health="ok", connected_since=_since(600))
    r = ev_spec_from_state(FALLBACK_OPTS, st, NOW)
    assert r.reason is None and r.source == "soc"
    assert r.spec.soft_target_kwh == pytest.approx(30.0)


@pytest.mark.parametrize("health", ["stale", "unavailable"])
def test_fallback_plans_towards_minimum_target_after_wait(health):
    st = EvState(True, soc_health=health, connected_since=_since(31))
    r = ev_spec_from_state(FALLBACK_OPTS, st, NOW)
    assert r.reason == "soc_fallback_min_target"
    assert r.source == "unknown_soc_min_target"
    assert r.spec.soft_target_kwh == pytest.approx(25.0)  # 0.5 * 50 kWh


def test_fallback_never_exceeds_target_soc_and_skips_implausible():
    opts = {**FALLBACK_OPTS, "ev_unknown_soc_min_target": 0.95}
    st = EvState(True, soc_health="stale", connected_since=_since(60))
    r = ev_spec_from_state(opts, st, NOW)
    assert r.spec.soft_target_kwh == pytest.approx(40.0)  # target 0.8 * 50
    st = EvState(True, soc_health="implausible", connected_since=_since(60))
    assert ev_spec_from_state(FALLBACK_OPTS, st, NOW).reason == "soc_implausible"


def _limit_opts(**extra):
    return {**SOC_OPTS, "ev_charge_limit_entity": "number.car_limit", **extra}


def _need(opts, car_limit, soc=50.0):
    st = EvState(True, soc=soc, soc_health="ok", car_limit=car_limit)
    return ev_spec_from_state(opts, st, NOW)


def test_car_limit_is_the_target_soc():  # AC-1
    opts = {k: v for k, v in _limit_opts().items() if k != "ev_target_soc"}
    r = _need(opts, 80.0)
    assert r.reason is None and r.target_source == "car_limit"
    assert r.spec.soft_target_kwh == pytest.approx(15.0)  # (0.8 - 0.5) * 50


def test_override_decides_between_car_limit_and_stored_target():  # AC-2
    stored = {"ev_target_soc": 0.6}
    on = _need(_limit_opts(**stored, ev_target_soc_override=True), 80.0)
    assert on.target_source == "override"
    assert on.spec.soft_target_kwh == pytest.approx(5.0)
    for off in ({}, {"ev_target_soc_override": False}):
        r = _need(_limit_opts(**stored, **off), 80.0)
        assert r.target_source == "car_limit"
        assert r.spec.soft_target_kwh == pytest.approx(15.0)


@pytest.mark.parametrize(("car_limit", "expected_kwh"), [(100.0, 25.0), (70.0, 10.0)])
def test_ev_charge_limit_option_caps_nothing(car_limit, expected_kwh):
    # AC-1, AC-2: the readable car limit is the only target (50 kWh, SoC 50 %).
    r = _need(_limit_opts(ev_charge_limit=0.8), car_limit)
    assert r.target_source == "car_limit"
    assert r.planned_target_pct == pytest.approx(car_limit)
    assert r.spec.soft_target_kwh == pytest.approx(expected_kwh)


def test_unreadable_car_limit_fallback_is_uncapped():  # AC-3
    r = _need(_limit_opts(ev_target_soc=0.9, ev_charge_limit=0.6), None)
    assert r.target_source == "option"
    assert r.planned_target_pct == pytest.approx(90.0)
    assert r.spec.soft_target_kwh == pytest.approx(20.0)  # (0.9 - 0.5) * 50


@pytest.mark.parametrize("car_limit", [None, 0.0, -3.0, float("nan")])
def test_unreadable_car_limit_falls_back_with_reason(car_limit):  # AC-4
    r = _need(_limit_opts(ev_target_soc=0.6), car_limit)
    assert r.reason == "car_limit_unavailable"
    assert r.target_source == "option"
    assert r.spec.soft_target_kwh == pytest.approx(5.0)


def test_unreadable_soc_still_reports_its_reason_with_a_car_limit():  # AC-4
    r = _need(_limit_opts(), 80.0, soc=None)
    assert r.spec is None and r.reason == "soc_unavailable"


def test_unknown_soc_fallback_is_capped_by_the_car_limit():
    opts = _limit_opts(
        ev_unknown_soc_min_target=0.9, ev_unknown_soc_wait_min=0.0, ev_battery_kwh=50.0
    )
    st = EvState(
        True,
        soc=None,
        soc_health="stale",
        car_limit=70.0,
        connected_since=NOW - timedelta(hours=1),
    )
    r = ev_spec_from_state(opts, st, NOW)
    assert r.reason == "soc_fallback_min_target"
    assert r.spec.soft_target_kwh == pytest.approx(0.7 * 50.0)


def test_without_the_new_options_results_are_unchanged():  # AC-6
    st = EvState(True, soc=20.0, soc_health="ok", car_limit=30.0)
    r = ev_spec_from_state(SOC_OPTS, st, NOW)
    assert r.reason is None and r.target_source == "option"
    assert r.spec.soft_target_kwh == pytest.approx(30.0)
    # The override alone, without an entity, changes nothing either.
    r2 = ev_spec_from_state({**SOC_OPTS, "ev_target_soc_override": True}, st, NOW)
    assert r2.spec.soft_target_kwh == pytest.approx(30.0)


# --- #3947: 24 h horizon from plug-in, departure only shortens it ----------

NO_DEPARTURE = {k: v for k, v in OPTS.items() if k != "ev_departure_time"}


def test_3947_ac1_no_departure_horizon_is_24h_from_plug_in():
    since = NOW - timedelta(hours=3)  # 07:07, quarter 07:00 -> ends 07:07 + 24 h
    r = ev_spec_from_state(
        NO_DEPARTURE, EvState(True, connected_since=since), NOW, steps=200
    )
    # first quarter 10:00; plug-in + 24 h = next day 07:07 -> 21 h 7 min -> 85.
    assert r.reason is None and r.spec.departure_step == 85
    on_grid = NOW.replace(minute=0)  # plug-in on a quarter boundary
    r = ev_spec_from_state(
        NO_DEPARTURE, EvState(True, connected_since=on_grid), NOW, steps=200
    )
    assert r.spec.departure_step == 96  # exactly 24 h from plug-in


def test_3947_ac2_early_departure_shortens_late_one_does_not_extend():
    since = NOW - timedelta(hours=3)
    st = EvState(True, connected_since=since)
    early = ev_spec_from_state(OPTS, st, NOW, steps=200)  # departure 17:00
    assert early.spec.departure_step == 28
    late = ev_spec_from_state(
        {**OPTS, "ev_departure_time": "08:00:00"}, st, NOW, steps=200
    )
    # 08:00 next day is 88 quarters away but plug-in + 24 h ends at 85.
    assert late.spec.departure_step == 85


def test_3947_ac3_plan_without_power_capacity_efficiency_departure_settings():
    opts = {"ev_planning_enabled": True, "ev_required_energy_kwh": 10.0}
    r = ev_spec_from_state(opts, EvState(True), NOW)
    assert r.reason is None and r.spec is not None
    assert r.spec.departure_step == 96
    assert 0 < r.spec.power_min_kw < r.spec.power_max_kw


def test_3947_unknown_plug_in_falls_back_to_first_observed_cycle():
    r = ev_spec_from_state(NO_DEPARTURE, EvState(True, connected_since=None), NOW)
    assert r.spec.departure_step == 96


def test_3947_plug_in_older_than_24h_keeps_a_one_step_plan():
    since = NOW - timedelta(hours=30)
    r = ev_spec_from_state(
        NO_DEPARTURE, EvState(True, connected_since=since), NOW, steps=200
    )
    assert r.spec.departure_step == 1


def test_3947_ac4_horizon_starts_at_the_restored_plug_in_time():
    from custom_components.alpha_ems_manager.ems.ev.connection import (
        ConnectionTracker,
    )

    t0 = NOW - timedelta(hours=3)
    tracker = ConnectionTracker()
    tracker.observe(t0 - timedelta(minutes=1), False)
    tracker.observe(t0, True)
    restored = ConnectionTracker.from_snapshot(tracker.snapshot())
    assert restored.open_window().plug_in == t0
    r = ev_spec_from_state(
        NO_DEPARTURE,
        EvState(True, connected_since=restored.open_window().plug_in),
        NOW,
        steps=200,
    )
    assert r.spec.departure_step == 85


def test_awaiting_authorization_plans_only_when_asked():
    opts = {**SOC_OPTS, "ev_battery_kwh": 50.0}
    state = EvState(True, soc=54.0, soc_health="ok", awaiting_authorization=True)
    default = ev_spec_from_state(opts, state, NOW)
    assert default.spec is None and default.reason == "awaiting_authorization"
    assert default.awaiting_authorization is False
    shadow = ev_spec_from_state(
        opts, state, NOW, plan_while_awaiting_authorization=True
    )
    assert shadow.spec is not None and shadow.reason is None
    assert shadow.awaiting_authorization is True
    plain = ev_spec_from_state(opts, replace(state, awaiting_authorization=False), NOW)
    assert plain.awaiting_authorization is False


@pytest.mark.parametrize(
    ("opts", "state", "reason"),
    [
        ({**OPTS, "ev_planning_enabled": False}, EvState(True), "disabled"),
        (OPTS, None, "state_unknown"),
        (OPTS, EvState(False, awaiting_authorization=True), "not_connected"),
    ],
)
def test_plan_flag_keeps_other_no_spec_reasons(opts, state, reason):
    r = ev_spec_from_state(opts, state, NOW, plan_while_awaiting_authorization=True)
    assert r.spec is None and r.reason == reason


def test_planned_target_and_car_limit_pct_without_a_cap():  # AC-1
    opts = _limit_opts(ev_target_soc=0.8, ev_charge_limit=0.8)
    r = _need(opts, 100.0)
    assert r.planned_target_pct == pytest.approx(100.0)
    assert r.car_limit_pct == 100.0


def test_override_keeps_its_source_and_reports_the_mismatch_inputs():  # AC-3
    r = _need(_limit_opts(ev_target_soc=0.6, ev_target_soc_override=True), 90.0)
    assert r.target_source == "override"
    assert r.planned_target_pct == pytest.approx(60.0)
    assert r.car_limit_pct == 90.0


def test_unknown_car_limit_gives_no_car_limit_pct():  # AC-2
    r = _need(_limit_opts(ev_target_soc=0.7), None)
    assert r.car_limit_pct is None
    assert r.planned_target_pct == pytest.approx(70.0)


def test_early_return_paths_leave_both_pct_fields_none():  # AC-2
    r = ev_spec_from_state(
        {**_limit_opts(), "ev_planning_enabled": False},
        EvState(False, car_limit=100.0),
        NOW,
    )
    assert r.spec is None
    assert r.car_limit_pct is None and r.planned_target_pct is None
    r = ev_spec_from_state(_limit_opts(), EvState(False, car_limit=100.0), NOW)
    assert r.car_limit_pct is None and r.planned_target_pct is None
