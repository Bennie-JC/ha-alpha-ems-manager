"""Tests for the integration-to-optimizer inputs bridge."""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import RiskLevel
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems.optimizer import solve_plan
from custom_components.alpha_ems_manager.ems.reserve_model import rounded_cutoff_percent
from custom_components.alpha_ems_manager.ems.tariffs.model import TariffRules
from custom_components.alpha_ems_manager.ems.tariffs.netting_headroom import (
    NettingHeadroom,
)
from custom_components.alpha_ems_manager.ems.tariffs.year_totals import YearTotals

T0 = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
NOW = T0 + timedelta(hours=10, minutes=7)


def _fc(n: int, v: float, start: datetime = T0) -> ForecastSeries:
    p = (v,) * n
    return ForecastSeries(T0, start, 15, p, p, p)


def _snap(**kw) -> b.BridgeSnapshot:
    base = {
        "now": NOW,
        "soc_kwh": 5.0,
        "battery_capacity_kwh": 10.0,
        "battery_min_soc_percent": 10.0,
        "battery_max_charge_kw": 5.0,
        "battery_max_discharge_kw": 5.0,
        "battery_round_trip_efficiency_percent": 90.0,
        "market_prices": tuple(0.1 + 0.001 * (i % 10) for i in range(400)),
        "prices_start": T0,
        "load_forecast": _fc(400, 0.2),
        "pv_forecast": _fc(400, 0.1),
        "tariff": TariffRules(
            energy_tax=0.1, purchase_margin=0.015, export_adjustment=0.0182
        ),
    }
    base.update(kw)
    return b.BridgeSnapshot(**base)


def test_synthetic_snapshot_gives_inputs():
    r = b.build_problem_inputs(_snap())
    assert r.reason == "ok" and r.inputs is not None
    p = r.inputs.problem
    assert 96 <= p.steps <= 192
    assert len(p.import_price) == len(p.load_kwh) == len(p.pv_kwh) == p.steps


def test_unconfirmed_tariffs_block_arbitrage_in_the_problem():
    ok = b.build_problem_inputs(_snap())
    assert ok.inputs is not None and ok.inputs.problem.block_arbitrage is False
    snap = _snap(tariffs_confirmed=False, tariff_reasons=("no_tariff_options",))
    r = b.build_problem_inputs(snap)
    assert r.inputs is not None and r.inputs.problem.block_arbitrage is True


def _steps() -> int:
    r = b.build_problem_inputs(_snap())
    assert r.inputs is not None
    return r.inputs.problem.steps


def test_blocked_quarters_become_a_per_step_mask_in_the_problem():
    n = _steps()
    mask = (False,) * (n - 8) + (True,) * 8
    snap = _snap(
        tariffs_confirmed=False,
        tariff_reasons=("no_profile",),
        tariff_blocked_steps=mask,
    )
    r = b.build_problem_inputs(snap)
    assert r.inputs is not None
    p = r.inputs.problem
    assert p.block_arbitrage is False
    assert tuple(p.block_arbitrage_steps) == mask
    assert p.terminal is None and p.terminal_basis == "none_unconfirmed_tariffs"


def test_global_reason_blocks_every_step_even_with_a_mask():
    n = _steps()
    mask = (False,) * (n - 8) + (True,) * 8
    snap = _snap(
        tariffs_confirmed=False,
        tariff_blocked_steps=mask,
        tariff_global_block=True,
    )
    r = b.build_problem_inputs(snap)
    assert r.inputs is not None
    assert r.inputs.problem.block_arbitrage is True
    assert r.inputs.problem.block_arbitrage_steps is None


def test_unusable_mask_falls_back_to_the_global_block():
    snap = _snap(tariffs_confirmed=False, tariff_blocked_steps=(True, False))
    r = b.build_problem_inputs(snap)
    assert r.inputs is not None and r.inputs.problem.block_arbitrage is True


def test_confirmed_tariffs_ignore_the_mask():
    r = b.build_problem_inputs(_snap(tariff_blocked_steps=(True,) * _steps()))
    assert r.inputs is not None
    assert r.inputs.problem.block_arbitrage is False
    assert r.inputs.problem.block_arbitrage_steps is None


def test_masked_plan_keeps_early_quarters_free_and_blocks_the_tail():
    n = _steps()
    k = n - 8
    snap = _snap(
        tariffs_confirmed=False,
        tariff_blocked_steps=(False,) * k + (True,) * 8,
        pv_forecast=_fc(400, 0.0),
    )
    r = b.build_problem_inputs(snap)
    assert r.inputs is not None
    from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

    sol = build_and_solve(r.inputs.problem)
    assert sol.export_kwh[k:].sum() == pytest.approx(0.0, abs=1e-9)
    assert sol.charge_ac_kwh[k:].sum() == pytest.approx(0.0, abs=1e-9)


@pytest.mark.parametrize(
    "reason", ["profile_needs_confirmation", "no_profile_for_date"]
)
def test_unconfirmed_or_missing_quarter_profile_blocks_arbitrage(reason):
    r = b.build_problem_inputs(_snap(tariffs_confirmed=False, tariff_reasons=(reason,)))
    assert r.inputs is not None and r.inputs.problem.block_arbitrage is True


def test_short_horizon_is_cut_to_available_data():
    r = b.build_problem_inputs(_snap(market_prices=(0.1,) * (40 + 100)))
    assert r.inputs is not None and r.inputs.problem.steps == 100


def test_too_short_prices_or_forecast():
    assert b.build_problem_inputs(_snap(market_prices=(0.1,) * (40 + 7))).reason == (
        "no_prices"
    )
    short = _fc(40 + 7, 0.2)
    assert b.build_problem_inputs(_snap(load_forecast=short)).reason == "no_forecast"


@pytest.mark.parametrize(
    ("kw", "reason"),
    [
        ({"market_prices": ()}, "no_prices"),
        ({"prices_start": None}, "no_prices"),
        ({"tariff": None}, "no_prices"),
        ({"soc_kwh": None}, "no_soc"),
        ({"soc_kwh": float("nan")}, "no_soc"),
        ({"load_forecast": None}, "no_forecast"),
        ({"pv_forecast": None}, "no_forecast"),
        ({"battery_capacity_kwh": None}, "invalid_config"),
        ({"battery_capacity_kwh": -1.0}, "invalid_config"),
        ({"battery_round_trip_efficiency_percent": 0.0}, "invalid_config"),
        ({"now": datetime(2027, 1, 5, 10)}, "invalid_config"),
    ],
)
def test_missing_inputs_never_raise(kw, reason):
    r = b.build_problem_inputs(_snap(**kw))
    assert r.inputs is None and r.reason == reason


def test_starts_are_utc_quarters_and_increasing():
    r = b.build_problem_inputs(_snap())
    p = r.inputs.problem
    # The horizon starts on the quarter containing now (10:00 = index 40) and
    # steps are consecutive quarters, so prices follow the source series.
    assert p.step_h == 0.25
    tariff = _snap().tariff
    market = _snap().market_prices[40 : 40 + p.steps]
    imports, _ = b.quarter_prices(market, tariff)
    assert list(p.import_price) == pytest.approx(imports)


def test_battery_mapping():
    p = b.build_problem_inputs(_snap()).inputs.problem
    # 10 % floor planned as its rounded write floor (11 %).
    assert p.battery.usable_kwh == pytest.approx(8.9, abs=1e-9)
    (band,) = p.battery.bands
    assert band.eta_charge == pytest.approx(math.sqrt(0.9))
    assert band.eta_discharge == pytest.approx(0.948683, abs=1e-6)
    assert p.battery.max_charge_kw == 5.0


def test_soc_below_floor_is_the_measured_value():
    r = b.build_problem_inputs(_snap(soc_kwh=0.4))
    assert r.inputs.soc_kwh == pytest.approx(0.4)
    assert r.inputs.problem.soc0_kwh == pytest.approx(0.4)
    assert r.inputs.problem.recovery_soc0_kwh == pytest.approx(0.4)


def test_soc_is_clamped_to_zero_and_max():
    assert b.build_problem_inputs(_snap(soc_kwh=-2.0)).inputs.soc_kwh == 0.0
    top = b.build_problem_inputs(_snap(soc_kwh=50.0)).inputs.soc_kwh
    assert 5.0 < top <= 10.0


def test_soc_above_floor_is_unchanged():
    r = b.build_problem_inputs(_snap(soc_kwh=5.0))
    assert r.inputs.problem.soc0_kwh == pytest.approx(5.0)


def test_sign_conventions():
    # Import positive and above export; negative market gives negative export.
    snap = _snap(market_prices=(-0.05,) * 400)
    p = b.build_problem_inputs(snap).inputs.problem
    assert p.import_price[0] > 0
    assert p.export_price[0] < 0
    assert p.load_kwh[0] >= 0 and p.pv_kwh[0] >= 0
    assert p.soc0_kwh == 5.0  # absolute DC kWh, not above minimum


def test_fingerprint_changes_with_prices():
    a = b.build_problem_inputs(_snap()).inputs
    c = b.build_problem_inputs(_snap(market_prices=(0.2,) * 400)).inputs
    assert a.price_set_id != c.price_set_id
    assert replace(_snap()) == _snap()


class _ReadOnly:
    def __init__(self, inner):
        object.__setattr__(self, "_inner", inner)

    def __getattr__(self, name):
        v = getattr(self._inner, name)
        return _ReadOnly(v) if isinstance(v, SimpleNamespace) else v

    def __setattr__(self, name, value):
        raise AssertionError(f"write to {name}")


def test_snapshot_from_coordinator_reads_only():
    s = _snap()
    cfg = SimpleNamespace(
        battery_capacity_kwh=10.0,
        battery_min_soc_percent=10.0,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_round_trip_efficiency_percent=90.0,
        allow_grid_charging=True,
    )
    coord = _ReadOnly(
        SimpleNamespace(
            config=cfg,
            soc_kwh=5.0,
            market_prices=s.market_prices,
            prices_start=T0,
            load_forecast=s.load_forecast,
            pv_forecast=s.pv_forecast,
            tariff_rules=s.tariff,
        )
    )
    snap = b.snapshot_from_coordinator(coord, NOW)
    # The efficiency day is the wall-clock local date; everything else is equal.
    assert snap == replace(
        s,
        battery_efficiency_today=snap.battery_efficiency_today,
        wear_options=snap.wear_options,
    )
    assert b.build_problem_inputs(snap).reason == "ok"


def test_snapshot_from_bare_coordinator_gives_reason_not_error():
    snap = b.snapshot_from_coordinator(SimpleNamespace(), NOW)
    assert b.build_problem_inputs(snap).inputs is None


def test_final_import_and_export_prices_replace_the_tariff():
    imp = tuple(0.30 + 0.001 * (i % 7) for i in range(400))
    exp = tuple(0.04 for _ in range(400))
    snap = _snap(market_prices=(), tariff=None, import_prices=imp, export_prices=exp)
    res = b.build_problem_inputs(snap)
    assert res.reason == "ok"
    off = (NOW - T0) // timedelta(minutes=15)
    assert res.inputs.problem.import_price[0] == imp[off]
    assert res.inputs.problem.export_price[0] == 0.04
    short = _snap(
        market_prices=(), tariff=None, import_prices=imp, export_prices=exp[:50]
    )
    assert b.build_problem_inputs(short).reason == "no_prices"


def _spec(**kw):
    return b._battery(_snap(**kw))


def test_no_learned_values_gives_the_configured_spec():
    assert _spec() == _spec(
        battery_standby_w=None,
        battery_round_trip_learned=None,
        battery_capacity_learned_kwh=None,
    )
    assert _spec().standby_kw == 0.0


def test_learned_round_trip_equals_configured_percent():
    assert _spec(
        battery_round_trip_learned=0.90, battery_round_trip_confidence=0.9
    ) == _spec(battery_round_trip_efficiency_percent=90.0)
    # This snapshot carries no windows_valid, so no learned value is proven.
    learned = _spec(battery_round_trip_learned=0.80, battery_round_trip_confidence=0.9)
    assert learned.bands[0].eta_charge == pytest.approx(math.sqrt(0.9))


def test_learned_standby_and_capacity_are_used_inside_bounds():
    spec = _spec(
        battery_standby_w=40.0,
        battery_standby_confidence=0.9,
        battery_capacity_learned_kwh=9.0,
    )
    assert spec.standby_kw == pytest.approx(0.04)
    assert spec.capacity_kwh == 9.0


@pytest.mark.parametrize(
    "kw",
    [
        {"battery_standby_w": float("nan"), "battery_standby_confidence": 0.9},
        {"battery_standby_w": 500.0, "battery_standby_confidence": 0.9},
        {"battery_standby_w": -1.0, "battery_standby_confidence": 0.9},
        {"battery_round_trip_learned": float("nan")},
        {"battery_round_trip_learned": 0.80, "battery_round_trip_confidence": 0.1},
        {"battery_round_trip_learned": 0.80},
        {"battery_capacity_learned_kwh": 3.0},
        {"battery_capacity_learned_kwh": 20.0},
        {"battery_capacity_learned_kwh": float("inf")},
    ],
)
def test_out_of_range_learned_values_fall_back(kw):
    assert _spec(**kw) == _spec()


@pytest.mark.parametrize("conf", [None, 0.0, 0.49, float("nan")])
def test_standby_below_threshold_or_unproven_uses_configured(conf):
    spec = _spec(battery_standby_w=40.0, battery_standby_confidence=conf)
    assert spec.standby_kw == 0.0
    assert spec == _spec()


@pytest.mark.parametrize("conf", [0.5, 1.0])
def test_standby_at_or_above_threshold_is_used(conf):
    spec = _spec(battery_standby_w=40.0, battery_standby_confidence=conf)
    assert spec.standby_kw == pytest.approx(0.04)


def test_snapshot_reads_learned_battery_from_the_coordinator():
    est = SimpleNamespace(
        standby_w=30.0,
        round_trip=0.9,
        capacity_kwh=9.5,
        confidence={"round_trip": 0.7, "standby_w": 0.8},
    )
    cfg = SimpleNamespace(battery_efficiency_override_percent=84.0)
    snap = b.snapshot_from_coordinator(
        SimpleNamespace(learned_battery=est, config=cfg), NOW
    )
    assert snap.battery_round_trip_confidence == 0.7
    assert snap.battery_standby_confidence == 0.8
    assert snap.battery_efficiency_override_percent == 84.0
    assert (
        snap.battery_standby_w,
        snap.battery_round_trip_learned,
        snap.battery_capacity_learned_kwh,
    ) == (30.0, 0.9, 9.5)
    none = b.snapshot_from_coordinator(SimpleNamespace(learned_battery=None), NOW)
    assert none.battery_standby_w is None


def test_planner_eta_is_sqrt_of_the_composed_round_trip_and_adds_no_idle():
    from custom_components.alpha_ems_manager.ems.forecast.battery_learn import (
        BatteryEstimate,
    )

    est = BatteryEstimate(
        standby_w=30.0,
        round_trip=0.968**2 * 0.98,
        capacity_kwh=10.0,
        confidence={"round_trip": 0.9, "standby_w": 0.9},
        round_trip_visible=0.98,
        inverter_efficiency=0.968,
    )
    cfg = SimpleNamespace(battery_efficiency_override_percent=None)
    snap = b.snapshot_from_coordinator(
        SimpleNamespace(learned_battery=est, config=cfg), NOW
    )
    spec = b._battery(
        _snap(
            battery_standby_w=snap.battery_standby_w,
            battery_standby_confidence=snap.battery_standby_confidence,
            battery_round_trip_learned=snap.battery_round_trip_learned,
            battery_round_trip_confidence=snap.battery_round_trip_confidence,
        )
    )
    # This snapshot carries no windows_valid, so no learned value is proven.
    assert math.sqrt(est.round_trip) == pytest.approx(0.968 * math.sqrt(0.98))
    expected = math.sqrt(0.9)  # configured anchor: no windows_valid passed
    assert spec.bands[0].eta_charge == pytest.approx(expected)
    assert spec.bands[0].eta_discharge == pytest.approx(expected)
    assert spec.standby_kw == pytest.approx(0.03)  # battery standby, unchanged
    # The planner load is the snapshot's own forecast: no idle power is added.
    assert snap.load_forecast is None


@pytest.mark.parametrize(
    ("option", "steering", "expected"),
    [
        (False, "ems_lp", False),
        (True, "alphaess_own", True),
        (True, "ems_lp", False),
        (True, "bogus", False),  # unknown parses to the default, ems_lp
    ],
)
def test_curtail_follows_option_and_steering(option, steering, expected):
    snap = _snap(pv_curtail_supported=option, steering=steering)
    r = b.build_problem_inputs(snap)
    assert r.inputs.problem.inverter.curtail_supported is expected


def test_curtail_defaults_off_for_existing_constructions():
    r = b.build_problem_inputs(_snap())
    assert r.inputs.problem.inverter.curtail_supported is False


def test_snapshot_reads_curtail_option_from_entry_options():
    entry = SimpleNamespace(
        data={}, options={"pv_curtail_supported": True, "steering": "alphaess_own"}
    )
    snap = b.snapshot_from_coordinator(SimpleNamespace(entry=entry), NOW)
    assert snap.pv_curtail_supported is True
    assert snap.steering == "alphaess_own"
    bare = b.snapshot_from_coordinator(SimpleNamespace(), NOW)
    assert bare.pv_curtail_supported is False
    assert bare.steering == "ems_lp"


def test_legacy_dp_never_reads_the_option():
    import pathlib

    root = pathlib.Path(b.__file__).parent
    readers = {
        p.name
        for p in root.rglob("*.py")
        if "CONF_PV_CURTAIL_SUPPORTED" in p.read_text()
        or "pv_curtail_supported" in p.read_text()
    }
    assert readers <= {
        "const.py",
        "config_flow.py",
        # Config-entry key mapping table (a list of key names, never a read).
        "config_keymap.py",
        "ems_bridge.py",
        "ems_runner.py",
        # Shadow-only insight replay (ems_runtime/missed.py), never the DP.
        "missed.py",
    }


def test_a_supplied_load_series_reaches_the_problem_unchanged():
    # The bridge adds nothing to the load: a series with the flexible roles
    # already added back (runner side) is what the LP gets.
    load = _fc(400, 0.37)
    r = b.build_problem_inputs(_snap(load_forecast=load))
    assert r.inputs is not None
    n = r.inputs.problem.steps
    assert list(r.inputs.problem.load_kwh) == list(load.p50[:n])


def _mispriced():
    imp = [0.30] * 400
    exp = [0.04] * 400
    off = (NOW - T0) // timedelta(minutes=15)
    for k in (2, 5):
        imp[off + k] = 0.10
        exp[off + k] = 0.12
    return tuple(imp), tuple(exp), off


def _assert_clamped(res, off):
    assert res.reason == "ok"
    assert res.export_clamped_steps == 2
    p = res.inputs.problem
    for k in (2, 5):
        assert p.export_price[k] == p.import_price[k]
    plan = solve_plan(p)
    assert all(not (s.import_kwh > 1e-6 and s.export_kwh > 1e-6) for s in plan.steps)


def test_bridge_clamps_tariff_path():
    # A very negative spot price drives import below export in two quarters.
    market = [0.3] * 400
    off = (NOW - T0) // timedelta(minutes=15)
    for k in (2, 5):
        market[off + k] = -0.6
    snap = _snap(
        market_prices=tuple(market),
        tariff=TariffRules(
            energy_tax=0.0, purchase_margin=0.015, export_adjustment=0.0182
        ),
    )
    res = b.build_problem_inputs(snap)
    p = res.inputs.problem
    assert res.export_clamped_steps == 2
    assert all(i >= e for i, e in zip(p.import_price, p.export_price, strict=True))
    plan = solve_plan(p)
    assert all(not (s.import_kwh > 1e-6 and s.export_kwh > 1e-6) for s in plan.steps)


def test_bridge_clamps_final_prices_path():
    imp, exp, off = _mispriced()
    snap = _snap(market_prices=(), tariff=None, import_prices=imp, export_prices=exp)
    _assert_clamped(b.build_problem_inputs(snap), off)


def test_bridge_does_not_clamp_normal_series():
    res = b.build_problem_inputs(_snap())
    assert res.export_clamped_steps == 0


def test_fingerprint_uses_clamped_exports():
    imp, exp, off = _mispriced()

    def run(e):
        s = _snap(market_prices=(), tariff=None, import_prices=imp, export_prices=e)
        return b.build_problem_inputs(s).inputs.price_set_id

    assert run(exp) == run(exp)
    other = list(exp)
    other[off + 2] = 0.50  # still clamped to 0.10: same digest
    assert run(tuple(other)) == run(exp)
    other[off + 3] = 0.05  # unclamped step changes
    assert run(tuple(other)) != run(exp)


def test_ac_limit_defaults_to_10kw_continuous_without_helper():
    # A 20 kW battery (10 + 10) must not become a 20 kW inverter limit.
    snap = _snap(
        inverter_max_ac_kw=None,
        battery_max_charge_kw=10.0,
        battery_max_discharge_kw=10.0,
    )
    p = b.build_problem_inputs(snap).inputs.problem
    assert p.inverter.max_ac_kw == 10.0


def test_missing_inverter_ac_limit_uses_the_option_default_not_the_battery():
    p = b.build_problem_inputs(_snap(inverter_max_ac_kw=None)).inputs.problem
    assert p.inverter.max_ac_kw == 10.0
    p = b.build_problem_inputs(_snap(inverter_max_ac_kw=6.0)).inputs.problem
    assert p.inverter.max_ac_kw == 6.0


def test_capability_wires_into_the_problem():
    from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
    from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
    from custom_components.alpha_ems_manager.ems.execution.capability import (
        ActuatorCapability,
    )

    plain = b.build_problem_inputs(_snap()).inputs.problem
    assert plain.max_battery_ac_kw is None
    assert plain.curtail_write_path and plain.grid_charge_write_path

    cap = ActuatorCapability.from_specs(
        BatterySpec(
            capacity_kwh=10.0,
        ),
        InverterSpec(max_ac_kw=5.0, curtail_supported=False),
        None,
    )
    r = b.build_problem_inputs(_snap(actuator_capability=cap))
    p = r.inputs.problem
    assert p.max_battery_ac_kw == cap.max_power_kw
    assert p.curtail_write_path is False  # no curtail write path exists
    assert p.grid_charge_write_path is True
    assert r.inputs.fallback_problem is None or (
        r.inputs.fallback_problem.max_battery_ac_kw == cap.max_power_kw
    )


def test_capability_without_grid_charge_kind_blocks_grid_charging():
    cap = SimpleNamespace(
        max_power_kw=3.0,
        uncommandable_actions=(),
        executable_row_kinds=("net_export",),
    )
    p = b.build_problem_inputs(_snap(actuator_capability=cap)).inputs.problem
    assert p.max_battery_ac_kw == 3.0
    assert p.curtail_write_path is True
    assert p.grid_charge_write_path is False
    assert solve_plan(p).status == "Optimal"


def test_without_capability_the_plan_is_unchanged():
    a = solve_plan(b.build_problem_inputs(_snap()).inputs.problem)
    c = solve_plan(
        b.build_problem_inputs(_snap(actuator_capability=None)).inputs.problem
    )
    assert a.steps == c.steps and a.objective_eur == c.objective_eur


def test_effective_round_trip_percent_selection():
    assert b.effective_round_trip_percent(90.0, None) == 90.0
    # No confidence, or too little: the configured value stays.
    assert b.effective_round_trip_percent(90.0, 0.80) == 90.0
    assert b.effective_round_trip_percent(90.0, 0.80, 0.2) == 90.0
    # This snapshot carries no windows_valid, so no learned value is proven.
    assert b.effective_round_trip_percent(90.0, 0.80, 0.9) == 90.0
    assert b.effective_round_trip_percent(90.0, 0.80, 0.9, 85.0) == 85.0


def _coordinator_with_options(options):
    cfg = SimpleNamespace(
        battery_capacity_kwh=10.0,
        battery_min_soc_percent=20.0,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_round_trip_efficiency_percent=90.0,
    )
    s = _snap()
    return SimpleNamespace(
        config=cfg,
        entry=SimpleNamespace(data={}, options=options),
        soc_kwh=5.0,
        market_prices=s.market_prices,
        prices_start=T0,
        load_forecast=s.load_forecast,
        pv_forecast=s.pv_forecast,
        tariff_rules=s.tariff,
    )


def test_manual_min_soc_feeds_the_lp_floor_while_the_reserve_is_off():
    snap = b.snapshot_from_coordinator(_coordinator_with_options({}), NOW)
    assert snap.battery_min_soc_percent == 20.0
    p = b.build_problem_inputs(snap).inputs.problem
    assert p.battery.min_soc_frac == pytest.approx(0.21)  # rounded write floor


# (reserve switched on, level floor now in percent or None, expected LP floor,
# expected enforced floor). The manual minimum in the fixture is 20 %; with the
# automatic reserve on it is dropped from the physical floor (#2513), leaving the
# fixed 10 % protection floor. The inverter cutoff read-back is never a floor
# input (it is the EMS's own reserve write when the managed reserve is on).
_FLOOR_RULE_CASES = [
    pytest.param(False, None, 20.0, 20.0, id="reserve-off"),
    pytest.param(True, 30.0, 10.0, 30.0, id="reserve-on-not-raised"),
    pytest.param(True, 60.0, 10.0, 60.0, id="reserve-on-raised"),
]


@pytest.mark.parametrize(
    ("enabled", "level_now", "lp_floor", "enforced_floor"), _FLOOR_RULE_CASES
)
def test_lp_floor_and_enforced_floor_follow_the_one_reserve_rule(
    enabled, level_now, lp_floor, enforced_floor
):
    from custom_components.alpha_ems_manager.ems.emergency_reserve.runtime import (
        effective_discharge_floor_percent,
    )

    opts = {"emergency_reserve_enabled": True} if enabled else {}
    snap = b.snapshot_from_coordinator(_coordinator_with_options(opts), NOW)
    # Reserve off: the manual minimum, never below the fixed protection floor.
    # Reserve on: the manual minimum is dropped (#2513), the fixed 10 % protection
    # is the floor. The higher level floor is enforced. No cutoff read-back.
    assert snap.battery_min_soc_percent == lp_floor
    p = b.build_problem_inputs(snap).inputs.problem
    assert p.battery.min_soc_frac == pytest.approx(
        rounded_cutoff_percent(lp_floor) / 100.0
    )
    assert p.emergency_floor_frac is None  # set per cycle by the runtime
    # The planner floor is the physical floor the enforcement starts from.
    assert (
        effective_discharge_floor_percent(snap.battery_min_soc_percent, level_now)
        == enforced_floor
    )
    if not enabled:
        assert snap.battery_min_soc_percent >= 20.0  # never below the manual min


def _pv_only_cap(kinds):
    return SimpleNamespace(
        max_power_kw=3.0,
        uncommandable_actions=(),
        executable_row_kinds=kinds,
    )


def test_pv_only_charge_stays_unset_without_the_row_kind():
    cap = _pv_only_cap(("grid_charge", "net_export"))
    snap = _snap(actuator_capability=cap, extended_dispatch_open=True)
    p = b.build_problem_inputs(snap).inputs.problem
    assert p.pv_only_charge is None


def test_pv_only_charge_stays_unset_when_the_gate_is_closed():
    cap = _pv_only_cap(("grid_charge", "pv_only_charge"))
    p = b.build_problem_inputs(_snap(actuator_capability=cap)).inputs.problem
    assert p.pv_only_charge is None


def test_pv_only_charge_filled_with_row_kind_and_open_gate():
    cap = _pv_only_cap(("grid_charge", "pv_only_charge"))
    snap = _snap(actuator_capability=cap, extended_dispatch_open=True)
    p = b.build_problem_inputs(snap).inputs.problem
    assert p.pv_only_charge == (True,) * p.steps
    assert solve_plan(p).status == "Optimal"


def test_curtail_write_path_is_true_only_while_the_gate_is_open():
    from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
    from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
    from custom_components.alpha_ems_manager.ems.execution.capability import (
        ActuatorCapability,
    )

    spec = (
        BatterySpec(
            capacity_kwh=10.0,
        ),
        InverterSpec(max_ac_kw=5.0, curtail_supported=False),
        None,
    )
    closed = ActuatorCapability.from_specs(*spec)
    opened = ActuatorCapability.from_specs(*spec, pv_switch_open=True)
    mode1_only = ActuatorCapability.from_specs(*spec, extended_dispatch_open=True)
    shut = b.build_problem_inputs(_snap(actuator_capability=closed)).inputs.problem
    live = b.build_problem_inputs(_snap(actuator_capability=opened)).inputs.problem
    assert shut.curtail_write_path is False
    assert live.curtail_write_path is True
    # The mode-1 flag alone neither opens curtail nor loses its own row kinds.
    assert "curtail" in mode1_only.uncommandable_actions
    assert mode1_only.executable_row_kinds != closed.executable_row_kinds
    assert opened.executable_row_kinds == closed.executable_row_kinds


def test_resolve_coordinator_efficiency_reads_windows_valid_of_a_real_estimate():
    from custom_components.alpha_ems_manager.ems.forecast.battery_learn import (
        BatteryEstimate,
    )

    cfg = SimpleNamespace(
        battery_round_trip_efficiency_percent=90.0,
        battery_efficiency_override_percent=None,
    )

    def resolve(windows):
        est = BatteryEstimate(
            None,
            0.82,
            None,
            confidence={"round_trip": 0.8},
            windows_valid=windows,
        )
        return b.resolve_coordinator_efficiency(
            SimpleNamespace(config=cfg, learned_battery=est)
        )

    proven = resolve(6)
    assert proven.source == "learned"
    assert proven.value_pct == pytest.approx(82.0)
    assert resolve(1).source != "learned"


def test_resolve_coordinator_efficiency_sources():
    cfg = SimpleNamespace(
        battery_round_trip_efficiency_percent=90.0,
        battery_efficiency_override_percent=None,
    )
    est = SimpleNamespace(
        round_trip=0.82, confidence={"round_trip": 0.8}, windows_valid=6
    )
    learned = b.resolve_coordinator_efficiency(
        SimpleNamespace(config=cfg, learned_battery=est)
    )
    assert (learned.source, learned.confidence) == ("learned", 0.8)
    assert learned.value_pct == pytest.approx(82.0)
    thin = SimpleNamespace(
        round_trip=0.82, confidence={"round_trip": 0.1}, windows_valid=6
    )
    assert b.resolve_coordinator_efficiency(
        SimpleNamespace(config=cfg, learned_battery=thin)
    ).value_pct == pytest.approx(90.0)
    cfg_override = SimpleNamespace(
        battery_round_trip_efficiency_percent=90.0,
        battery_efficiency_override_percent=70.0,
    )
    over = b.resolve_coordinator_efficiency(
        SimpleNamespace(config=cfg_override, learned_battery=est)
    )
    assert (over.source, over.value_pct) == ("override", 70.0)
    few = SimpleNamespace(round_trip=0.82, confidence={"round_trip": 0.9})
    r_few = b.resolve_coordinator_efficiency(
        SimpleNamespace(config=cfg, learned_battery=few)
    )
    assert (r_few.source, r_few.not_used_reason) == ("default", "insufficient_evidence")
    none = b.resolve_coordinator_efficiency(
        SimpleNamespace(config=cfg, learned_battery=None)
    )
    assert (none.source, none.value_pct) == ("default", 90.0)


_RT_FIELDS = (
    "battery_round_trip_learned",
    "battery_round_trip_confidence",
    "battery_round_trip_windows_valid",
    "battery_round_trip_last_trusted",
    "battery_efficiency_today",
)


def _held_coordinator(day, round_trip=0.5, conf=0.9):
    """A coordinator whose latest run was rejected after a trusted one on ``day``."""
    cfg = SimpleNamespace(
        battery_round_trip_efficiency_percent=90.0,
        battery_efficiency_override_percent=None,
        battery_capacity_kwh=10.0,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_min_soc_percent=10.0,
    )
    est = SimpleNamespace(
        round_trip=round_trip,
        confidence={"round_trip": conf},
        windows_valid=6,
        last_trusted={"value_pct": 84.0, "confidence": 0.8, "day": day.isoformat()},
    )
    return SimpleNamespace(config=cfg, learned_battery=est)


def test_planner_snapshot_carries_the_last_trusted_value_after_a_rejected_run():
    """AC-7 (and AC-1/AC-3 on the planner side)."""
    from datetime import date

    today = date(2026, 3, 20)
    coord = _held_coordinator(date(2026, 3, 10))
    with patch.object(b.dt_util, "now", return_value=datetime(2026, 3, 20, 12)):
        res = b.resolve_coordinator_efficiency(coord)
        snap = b.snapshot_from_coordinator(coord, NOW)
        assert (res.source, res.age_days) == ("last_trusted", 10)
        assert res.value_pct == pytest.approx(84.0)
        assert snap.battery_round_trip_last_trusted.value_pct == 84.0
        assert snap.battery_efficiency_today == today
        # The LP battery spec uses the held value: eta = sqrt(0.84).
        spec = _spec(**{k: getattr(snap, k) for k in _RT_FIELDS})
    assert spec.bands[0].eta_charge == pytest.approx(math.sqrt(0.84))
    # After the expiry the configured value applies again.
    expired = _held_coordinator(date(2026, 1, 1))
    with patch.object(b.dt_util, "now", return_value=datetime(2026, 3, 20, 12)):
        res = b.resolve_coordinator_efficiency(expired)
        snap = b.snapshot_from_coordinator(expired, NOW)
        spec = _spec(**{k: getattr(snap, k) for k in _RT_FIELDS})
    assert (res.source, res.value_pct) == ("default", 90.0)
    assert spec.bands[0].eta_charge == pytest.approx(math.sqrt(0.90))


def test_old_section_without_last_trusted_behaves_as_before():
    """AC-4."""
    coord = _held_coordinator(__import__("datetime").date(2026, 3, 10))
    del coord.learned_battery.last_trusted
    res = b.resolve_coordinator_efficiency(coord)
    assert (res.source, res.value_pct, res.age_days) == ("default", 90.0, None)


def test_netting_tariff_exports_sit_one_haircut_below_imports():
    market = tuple(0.1 + 0.01 * (i % 7) for i in range(400))
    on = b.build_problem_inputs(
        _snap(
            market_prices=market,
            tariff=TariffRules(
                energy_tax=0.1,
                purchase_margin=0.015,
                export_adjustment=0.0182,
                netting=True,
            ),
        )
    ).inputs.problem
    for i, e in zip(on.import_price, on.export_price, strict=True):
        assert e == pytest.approx(i - b.NETTING_EXPORT_HAIRCUT_EUR_KWH)


def test_non_netting_prices_are_not_haircut():
    market = tuple(0.1 + 0.01 * (i % 7) for i in range(400))
    snap = _snap(
        market_prices=market,
        tariff=TariffRules(
            energy_tax=0.1, purchase_margin=0.015, export_adjustment=0.0182
        ),
    )
    p = b.build_problem_inputs(snap).inputs.problem
    imports, exports = b.quarter_prices(market, snap.tariff)
    off = (NOW - T0) // timedelta(minutes=15)
    exports, _ = b.clamp_exports(imports, exports)
    assert list(p.export_price) == exports[off : off + len(p.export_price)]


def test_blocked_step_mask_defaults_empty_and_is_not_consumed_yet():
    assert _snap().tariff_blocked_steps == ()
    masked = _snap(tariff_blocked_steps=(False, True))
    plain = b.build_problem_inputs(_snap())
    assert b.build_problem_inputs(masked).inputs.problem == plain.inputs.problem


# --- marginal export price at the call site (december / year switch) ---------

D0 = datetime(2026, 12, 30, 0, 0, tzinfo=UTC)
D_NOW = datetime(2026, 12, 31, 20, 0, tzinfo=UTC)
NY = datetime(2027, 1, 1, 0, 0, tzinfo=UTC)
FEED = 0.04
_NET = TariffRules(
    energy_tax=0.1, purchase_margin=0.015, export_adjustment=0.0182, netting=True
)


def _net_snap(import_kwh: float | None, export_kwh: float = 0.0, **kw):
    n = 400
    flags = tuple(D0 + timedelta(minutes=15 * i) < NY for i in range(n))
    totals = (
        None
        if import_kwh is None
        else YearTotals(import_kwh, export_kwh, "statistics", False)
    )
    kw = {
        "feed_in_prices": (FEED,) * n,
        "inverter_max_ac_kw": 4.0,
        "market_prices": tuple(0.1 for _ in range(n)),
        **kw,
    }
    return _snap(
        now=D_NOW,
        prices_start=D0,
        load_forecast=_fc(n, 0.2, D0),
        pv_forecast=_fc(n, 0.1, D0),
        tariff=_NET,
        netting_quarters=flags,
        year_totals=totals,
        **kw,
    )


def _problem(snap):
    return b.build_problem_inputs(snap).inputs.problem


def _first_2027(p) -> int:
    return (NY - D_NOW) // timedelta(minutes=15)


def test_december_headroom_zero_exports_are_valued_at_feed_in():
    p = _problem(_net_snap(0.0))
    k = _first_2027(p)
    assert p.export_price[0] == pytest.approx(FEED)
    assert p.export_price[k] == pytest.approx(FEED)


def test_december_ample_headroom_exports_at_import_minus_tie_break():
    p = _problem(_net_snap(10_000.0))
    assert p.export_price[0] == pytest.approx(
        p.import_price[0] - b.NETTING_EXPORT_HAIRCUT_EUR_KWH
    )


def _peak_snap(import_kwh: float):
    n = 400
    start = (D_NOW - D0) // timedelta(minutes=15)
    market = [0.05] * n
    for i in range(start + 4, start + 12):
        market[i] = 0.5
    return _net_snap(
        import_kwh,
        soc_kwh=9.0,
        market_prices=tuple(market),
        battery_capacity_kwh=10.0,
    )


def _exported(snap) -> float:
    plan = solve_plan(_problem(snap))
    return sum(s.export_kwh for s in plan.steps[:12])


def test_headroom_changes_the_plan():
    # Battery full of cheap energy before a price peak in december.
    assert _exported(_peak_snap(10_000.0)) > _exported(_peak_snap(0.0)) + 1.0


def test_year_switch_quarters_use_own_feed_in_and_no_netting():
    snap = _net_snap(10_000.0)
    p = _problem(snap)
    k = _first_2027(p)
    # last december quarter still at import, first 2027 quarter at feed-in
    assert p.export_price[k - 1] == pytest.approx(
        p.import_price[k - 1] - b.NETTING_EXPORT_HAIRCUT_EUR_KWH
    )
    assert p.export_price[k] == pytest.approx(FEED)
    assert p.export_price[k + 5] == pytest.approx(FEED)


def test_without_year_totals_or_feed_in_the_flat_haircut_remains():
    for snap in (
        _net_snap(None),
        _net_snap(0.0, feed_in_prices=()),
    ):
        p = _problem(snap)
        k = _first_2027(p)
        for i, e in zip(p.import_price[:k], p.export_price[:k], strict=True):
            assert e == pytest.approx(i - b.NETTING_EXPORT_HAIRCUT_EUR_KWH)
        # Quarters on or after the netting end date are priced without netting.
        assert all(
            e < i - 0.01
            for i, e in zip(p.import_price[k:], p.export_price[k:], strict=True)
        )


@pytest.mark.parametrize(
    ("level", "mode"),
    [
        (RiskLevel.NORMAL, "normal"),
        (RiskLevel.ELEVATED, "elevated_risk"),
        (RiskLevel.ANNOUNCED, "outage_imminent"),
        (None, None),
    ],
)
def test_reserve_risk_level_sets_the_problem_recovery_mode(level, mode):
    result = b.build_problem_inputs(
        _snap(reserve_risk_level=level, reserve_source="test")
    )
    assert result.inputs.problem.recovery_mode == mode


@pytest.mark.parametrize("floor", [10.0, 12.0, 20.0], ids=["off", "on", "raised"])
def test_lp_through_the_bridge_plans_no_charge_above_the_margin_ceiling(floor):
    """AC-3/5: the snapshot's charge bound (margin applied) caps every quarter."""
    from custom_components.alpha_ems_manager.ems.insight.achievable_power import (
        CHARGE_POWER_MARGIN_FRACTION,
    )

    ceiling = 10.0 * (1.0 - CHARGE_POWER_MARGIN_FRACTION)
    prices = tuple([0.6] * 44 + [0.01] * 12 + [0.6] * 344)
    snap = _snap(
        battery_capacity_kwh=40.0,
        soc_kwh=12.0,
        battery_min_soc_percent=floor,
        battery_max_charge_kw=ceiling,
        battery_max_discharge_kw=10.0,
        market_prices=prices,
    )
    p = _problem(snap)
    assert p.battery.max_charge_kw == pytest.approx(ceiling)
    assert p.battery.min_soc_frac == pytest.approx(
        rounded_cutoff_percent(floor) / 100.0
    )
    plan = solve_plan(p)
    rates = [s.charge_ac_kwh / p.step_h for s in plan.steps]
    assert max(rates) > 0.0
    assert all(r <= ceiling + 1e-6 for r in rates)


# --- planned export consumes the netting headroom (#2527) --------------------


def _headroom_prices(planned_export=(), planned_import=(), off=0, quarters=24):
    imports = [0.35] * quarters
    exports = [0.30] * quarters
    snap = _snap(
        year_totals=YearTotals(5.0, 0.0, "statistics", False),
        feed_in_prices=(0.20,) * (quarters + off),
        netting_quarters=(True,) * (quarters + off),
        planned_export_kwh=tuple(planned_export),
        planned_import_kwh=tuple(planned_import),
    )
    # 12 kW AC is 3 kWh per quarter.
    return b._netting_exports(snap, imports, exports, off, 12.0)


def test_planned_export_series_default_to_empty():
    snap = _snap()
    assert snap.planned_export_kwh == ()
    assert snap.planned_import_kwh == ()


def test_zero_planned_export_keeps_the_headroom_for_later_quarters():
    full = 0.35
    without = _headroom_prices()
    assert without[0] == pytest.approx(full, abs=1e-3)
    assert without[1] < full - 0.01  # mix after two quarters
    planned = _headroom_prices(planned_export=[0.0] * 8 + [3.0] * 16)
    assert planned[:8] == pytest.approx([full] * 8, abs=1e-3)


def test_empty_series_equal_the_full_capacity_output():
    assert _headroom_prices(planned_export=(), planned_import=()) == (
        _headroom_prices()
    )


def test_planned_export_is_indexed_from_off():
    full = 0.35
    out = _headroom_prices(planned_export=[3.0] * 4 + [0.0] * 24, off=4)
    assert out[:8] == pytest.approx([full] * 8, abs=1e-3)


def test_series_that_does_not_reach_off_is_ignored():
    assert _headroom_prices(planned_export=[0.0] * 2, off=2) == _headroom_prices(off=2)


def test_planned_import_refills_the_headroom():
    base = _headroom_prices(planned_export=[3.0] * 24)
    refilled = _headroom_prices(planned_export=[3.0] * 24, planned_import=[3.0] * 24)
    assert refilled[-1] > base[-1]


# --- netting budget report and partial_year path (#2646) ---------------------


def _budget_report(totals, planned_export=(), quarters=8):
    snap = _snap(
        year_totals=totals,
        feed_in_prices=(0.20,) * quarters,
        netting_quarters=(True,) * quarters,
        planned_export_kwh=tuple(planned_export),
    )
    report: dict = {}
    prices = b._netting_exports(
        snap, [0.35] * quarters, [0.30] * quarters, 0, 12.0, report
    )
    return prices, report


def test_partial_year_ledger_gives_no_budget_and_feed_in_price_everywhere():
    totals = YearTotals(12.3, 0.0, "ledger", True)
    prices, report = _budget_report(totals)
    assert report["headroom_kwh"] == 0.0
    assert report["partial_year"] is True
    assert report["source"] == "ledger"
    assert report["quarters_at_import"] == 0
    assert report["quarters_at_feed_in"] == 8
    assert report["price_basis"] == ["feed_in"] * 8
    assert prices == pytest.approx([0.20] * 8)


def test_manual_balance_headroom_is_consumed_by_planned_export_only():
    totals = YearTotals(12.3, 0.0, "manual", False)
    # 4 kWh planned in quarter 2 only; every other quarter plans no export.
    planned = [0.0, 0.0, 4.0] + [0.0] * 5
    prices, report = _budget_report(totals, planned_export=planned)
    assert report["headroom_kwh"] == pytest.approx(12.3)
    assert report["partial_year"] is False
    assert report["source"] == "manual"
    assert report["price_basis"] == ["import"] * 8
    assert report["quarters_at_import"] == 8
    assert report["quarters_at_feed_in"] == 0
    assert all(p >= 0.35 - b.NETTING_EXPORT_HAIRCUT_EUR_KWH - 1e-9 for p in prices)


def test_manual_balance_runs_dry_after_planned_export_uses_the_headroom():
    totals = YearTotals(12.3, 0.0, "manual", False)
    prices, report = _budget_report(totals, planned_export=[3.0] * 8)
    assert report["price_basis"][0] == "import"
    assert report["price_basis"][-1] == "feed_in"
    assert prices[-1] == pytest.approx(0.20)


def test_build_problem_inputs_carries_the_netting_report():
    quarters = 400
    r = b.build_problem_inputs(
        _snap(
            tariff=TariffRules(
                energy_tax=0.1,
                purchase_margin=0.015,
                export_adjustment=0.0182,
                netting=True,
            ),
            year_totals=YearTotals(12.3, 0.0, "ledger", True),
            feed_in_prices=(0.05,) * quarters,
            netting_quarters=(True,) * quarters,
        )
    )
    assert r.netting is not None
    assert r.netting["partial_year"] is True
    assert r.netting["headroom_kwh"] == 0.0
    assert r.netting["quarters_at_import"] == 0


def test_no_netting_window_gives_no_report():
    assert b.build_problem_inputs(_snap()).netting is None


def test_export_margin_option_reaches_the_problem():
    r = b.build_problem_inputs(_snap(battery_export_margin_eur_per_kwh=0.01))
    assert r.inputs is not None
    assert r.inputs.problem.export_margin_eur_kwh == 0.01


@pytest.mark.parametrize("raw", [0.0, -1.0, float("nan"), None])
def test_export_margin_zero_or_unusable_restores_no_margin(raw):
    r = b.build_problem_inputs(_snap(battery_export_margin_eur_per_kwh=raw))
    assert r.inputs is not None
    assert r.inputs.problem.export_margin_eur_kwh == 0.0


def test_export_margin_is_read_from_the_coordinator_config():
    cfg = SimpleNamespace(battery_export_margin_eur_per_kwh=0.02)
    coord = SimpleNamespace(config=cfg)
    snap = b.snapshot_from_coordinator(coord, NOW)
    assert snap.battery_export_margin_eur_per_kwh == 0.02
    assert b.snapshot_from_coordinator(SimpleNamespace(), NOW) is not None


def test_export_margin_defaults_to_the_const_without_an_option():
    from custom_components.alpha_ems_manager.const import (
        DEFAULT_BATTERY_EXPORT_MARGIN_EUR_PER_KWH as default,
    )

    assert (
        b.BridgeSnapshot.__dataclass_fields__[
            "battery_export_margin_eur_per_kwh"
        ].default
        == default
    )
    snap = b.snapshot_from_coordinator(SimpleNamespace(config=SimpleNamespace()), NOW)
    assert snap.battery_export_margin_eur_per_kwh == default
    r = b.build_problem_inputs(_snap())
    assert r.inputs.problem.export_margin_eur_kwh == default


def test_export_margin_explicit_zero_stays_zero_from_the_config():
    cfg = SimpleNamespace(battery_export_margin_eur_per_kwh=0.0)
    snap = b.snapshot_from_coordinator(SimpleNamespace(config=cfg), NOW)
    assert snap.battery_export_margin_eur_per_kwh == 0.0


def _wide(n: int, v: float) -> ForecastSeries:
    return ForecastSeries(T0, T0, 15, (v * 0.0,) * n, (v,) * n, (v * 2.0,) * n)


def _margins(**kw):
    r = b.build_problem_inputs(
        _snap(load_forecast=_wide(400, 0.2), pv_forecast=_wide(400, 0.1), **kw)
    )
    assert r.inputs is not None
    return r.inputs.problem


def test_uncertainty_margin_is_max_of_flat_and_uncertainty_per_step():
    p = _margins(
        battery_export_margin_eur_per_kwh=0.0001,
        export_uncertainty_cap_eur_per_kwh=0.01,
    )
    m = p.export_margin_eur_kwh
    m = (m,) * p.steps if isinstance(m, float) else m
    assert all(0.0001 <= v <= 0.01 for v in m)
    assert max(m) > 0.0001
    # Large flat margin wins everywhere; the sum never appears.
    p = _margins(
        battery_export_margin_eur_per_kwh=0.05,
        export_uncertainty_cap_eur_per_kwh=0.01,
    )
    assert p.export_margin_eur_kwh == 0.05


def test_uncertainty_cap_zero_or_missing_bands_keep_the_flat_margin():
    p = _margins(
        battery_export_margin_eur_per_kwh=0.02, export_uncertainty_cap_eur_per_kwh=0.0
    )
    assert p.export_margin_eur_kwh == 0.02
    r = b.build_problem_inputs(
        _snap(
            battery_export_margin_eur_per_kwh=0.02,
            export_uncertainty_cap_eur_per_kwh=0.01,
        )
    )
    assert r.inputs.problem.export_margin_eur_kwh == 0.02  # flat bands: no spread


def test_uncertainty_margin_leaves_buy_side_and_hurdle_unchanged():
    base = _margins(battery_export_margin_eur_per_kwh=0.02)
    with_unc = _margins(
        battery_export_margin_eur_per_kwh=0.02, export_uncertainty_cap_eur_per_kwh=0.01
    )
    for f in ("import_price", "export_price", "hurdle_eur_kwh", "soc0_kwh"):
        assert getattr(with_unc, f) == getattr(base, f)
    assert with_unc.battery == base.battery


def _hurdle_coordinator(**cfg_extra):
    coord = _coordinator_with_options({})
    for k, v in cfg_extra.items():
        setattr(coord.config, k, v)
    return coord


def test_hurdle_report_matches_planner_hurdle():
    """The report and the planner use one argument tuple (AC-4)."""
    for margin in (0.0, 0.10):
        coord = _hurdle_coordinator(grid_charge_margin_eur_per_kwh=margin)
        snap = b.snapshot_from_coordinator(coord, NOW)
        battery = b._battery(snap)
        planner_hurdle, planned = b._hurdle_and_wear(snap, battery)
        report = b.hurdle_report(coord, NOW)
        assert report["effective_hurdle_eur_per_kwh"] == planner_hurdle
        assert report["inputs"]["wear_eur_per_dc_kwh"] == planned.wear_eur_per_dc_kwh
        assert report["inputs"]["usable_kwh"] == battery.usable_kwh


def test_hurdle_report_defaults_with_derived_wear_bind_on_wear():
    """Defaults and derived wear: hurdle 0, wear binds (AC-2)."""
    coord = _hurdle_coordinator(battery_capacity_kwh=22.8)
    snap = b.snapshot_from_coordinator(coord, NOW)
    assert b.wear_for_battery(snap, b._battery(snap)).source == "derived"
    report = b.hurdle_report(coord, NOW)
    assert report["effective_hurdle_eur_per_kwh"] == 0.0
    assert report["binding_margin"] == "wear"


def test_hurdle_report_high_grid_charge_margin_binds():
    """A 0.10 grid charge margin with the same wear gives a hurdle (AC-3)."""
    coord = _hurdle_coordinator(
        battery_capacity_kwh=22.8, grid_charge_margin_eur_per_kwh=0.10
    )
    report = b.hurdle_report(coord, NOW)
    assert report["effective_hurdle_eur_per_kwh"] > 0
    assert report["binding_margin"] == "grid_charge_margin"


def test_hurdle_report_without_battery_spec_has_null_fields():
    """Missing battery inputs give null fields, no exception (AC-5)."""
    coord = _hurdle_coordinator(battery_capacity_kwh=None)
    report = b.hurdle_report(coord, NOW)
    assert report["effective_hurdle_eur_per_kwh"] is None
    assert report["binding_margin"] is None
    assert set(report["inputs"]) == {
        "hold_threshold_eur_per_kwh",
        "export_margin_eur_per_kwh",
        "minimum_trade_gain_eur",
        "usable_kwh",
        "grid_charge_margin_eur_per_kwh",
        "wear_eur_per_dc_kwh",
        "eta_charge",
    }
    assert all(v is None for v in report["inputs"].values())
    assert b.hurdle_report(object(), NOW)["binding_margin"] is None


def test_uncertainty_cap_is_read_from_the_coordinator_config():
    cfg = SimpleNamespace(export_uncertainty_cap_eur_per_kwh=0.01)
    snap = b.snapshot_from_coordinator(SimpleNamespace(config=cfg), NOW)
    assert snap.export_uncertainty_cap_eur_per_kwh == 0.01


def _exposure(n_days: int, throughput_kwh: float) -> SimpleNamespace:
    days = {
        f"2026-01-{i + 1:02d}": {"step_quarters": 96, "throughput_kwh": throughput_kwh}
        for i in range(n_days)
    }
    return SimpleNamespace(days=days)


def _wear_coordinator(exposure, options=None):
    coord = _coordinator_with_options(
        {"battery_investment_eur": 5000.0, **(options or {})}
    )
    if exposure is not None:
        coord.wear_exposure = exposure
    return coord


def test_wear_cpy_est_is_filled_from_the_exposure_days():
    snap = b.snapshot_from_coordinator(_wear_coordinator(_exposure(30, 10.0)), NOW)
    # 0.5 equivalent cycle per day on the 10 kWh capacity, 30 days: observed only.
    assert snap.wear_usage_ratio == pytest.approx(0.5 * 365)


def test_wear_cpy_est_blends_the_prior_below_fourteen_days():
    snap = b.snapshot_from_coordinator(_wear_coordinator(_exposure(7, 10.0)), NOW)
    # 7 observed days of 0.5 cycle plus 7 prior days of 1.0 cycle, over 14 days.
    assert snap.wear_usage_ratio == pytest.approx(365 * (3.5 + 7) / 14)


def test_wear_cpy_est_is_the_prior_without_days():
    snap = b.snapshot_from_coordinator(_wear_coordinator(SimpleNamespace(days={})), NOW)
    assert snap.wear_usage_ratio == pytest.approx(365.0)


@pytest.mark.parametrize(
    "exposure",
    [
        None,
        SimpleNamespace(days=None),
        SimpleNamespace(days="x"),
        object(),
        5,
    ],
)
def test_garbage_exposure_resolves_to_the_plain_average_and_never_raises(exposure):
    coord = _wear_coordinator(exposure)
    assert b.usage_ratio_for(coord) is None
    snap = b.snapshot_from_coordinator(coord, NOW)
    assert snap.wear_usage_ratio is None
    plain = _wear_coordinator(None)
    assert b.resolved_wear_dc(coord).eur_per_dc_kwh == pytest.approx(
        b.resolved_wear_dc(plain).eur_per_dc_kwh
    )
    # Unknown estimate: the prior of 365 cycles per year, never factor 1.0.
    assert b.resolved_wear_dc(coord).inputs["marginal_factor"] == pytest.approx(
        365 / (10000 / 15)
    )


def test_unknown_cpy_estimate_planner_wear_is_the_prior_value():
    from custom_components.alpha_ems_manager.ems.optimizer.wear_derivation import (
        resolve_wear_dc,
    )

    coord = _wear_coordinator(None)
    assert b.usage_ratio_for(coord) is None
    snap = b.snapshot_from_coordinator(coord, NOW)
    assert snap.wear_usage_ratio is None
    battery = b._battery(snap)
    got = b.wear_for_battery(snap, battery)
    _cap, source = b._system_first_capacity(
        snap.battery_capacity_kwh, snap.battery_capacity_learned_kwh
    )
    band = battery.bands[0]
    prior = resolve_wear_dc(
        snap.wear_options,
        battery.capacity_kwh,
        source,
        band.eta_charge,
        band.eta_discharge,
        snap.wear_capacity_raise,
        365.0,
        usable_capacity_kwh=battery.usable_kwh,
        evidence_days=snap.wear_evidence_days,
        nominal_capacity_kwh=snap.battery_capacity_kwh,
        learned_capacity_kwh=snap.battery_capacity_learned_kwh,
    )
    assert got.inputs["cpy_est"] is None
    assert got.inputs["cpy_est_applied"] == 365.0
    assert got.eur_per_dc_kwh == prior.eur_per_dc_kwh


def test_non_dict_exposure_days_count_as_no_data_and_give_the_prior():
    coord = _wear_coordinator(SimpleNamespace(days={"a": 1, "b": None}))
    assert b.usage_ratio_for(coord) == pytest.approx(365.0)


def test_the_wear_basis_option_reaches_resolve_wear_dc_through_the_bridge():
    base = _wear_coordinator(_exposure(40, 12.0))
    snap = b.snapshot_from_coordinator(base, NOW)
    current = b.wear_for_battery(snap, b._battery(snap))
    assert current.inputs["wear_basis"] == "current"
    coord = _wear_coordinator(
        _exposure(40, 12.0), {"battery_wear_basis": "throughput_bound"}
    )
    snap = b.snapshot_from_coordinator(coord, NOW)
    got = b.wear_for_battery(snap, b._battery(snap))
    assert got.inputs["wear_basis"] == "throughput_bound"


def test_problem_carries_the_applied_wear_on_usable_capacity_not_the_stress():
    coord = _wear_coordinator(_exposure(40, 3.0))
    snap = b.snapshot_from_coordinator(coord, NOW)
    battery = b._battery(snap)
    res = b.wear_for_battery(snap, battery)
    assert snap.wear_evidence_days == b.evidence_days_for(coord)
    assert res.inputs["used_capacity_kwh"] == pytest.approx(battery.usable_kwh)
    assert res.inputs["applied_eur_per_dc_kwh"] == res.eur_per_dc_kwh
    wear = b.build_problem_inputs(snap).inputs.problem.battery.wear_eur_per_dc_kwh
    assert wear == pytest.approx(res.inputs["applied_eur_per_dc_kwh"])
    stress = res.inputs["stress_eur_per_dc_kwh"]
    assert stress > wear * 1.5


def test_every_reader_returns_the_same_wear_for_the_same_state():
    coord = _wear_coordinator(_exposure(40, 12.0))
    snap = b.snapshot_from_coordinator(coord, NOW)
    battery = b._battery(snap)
    planner = b.wear_for_battery(snap, battery)
    outside = b.resolved_wear_dc(coord)
    no_raise = b.resolved_wear_dc(coord, apply_raise=False)
    assert planner.inputs["cpy_est"] is not None
    assert planner.eur_per_dc_kwh == pytest.approx(outside.eur_per_dc_kwh)
    assert planner.eur_per_dc_kwh == pytest.approx(no_raise.eur_per_dc_kwh)
    assert no_raise.inputs["cpy_est"] == outside.inputs["cpy_est"]


def test_settlement_assumptions_and_applied_now_use_one_apply_raise():
    from custom_components.alpha_ems_manager import sensor_provider as sp

    coord = _wear_coordinator(_exposure(40, 12.0))
    seen: list[bool] = []
    real = b.resolved_wear_dc

    def spy(c, today=None, *, apply_raise=True):
        seen.append(apply_raise)
        return real(c, today, apply_raise=apply_raise)

    with patch.object(b, "resolved_wear_dc", spy):
        settled = b.settlement_assumptions(coord)["wear_eur_per_dc_kwh"]
        applied = sp._applied_wear_rate_now(coord)
    assert settled == pytest.approx(applied)
    assert seen == [b.WEAR_APPLY_RAISE, b.WEAR_APPLY_RAISE]


def test_lp_wear_coefficient_grows_with_the_usage_history():
    values = {}
    for name, tp in {"low": 3.0, "mid": 12.0, "high": 25.0}.items():
        snap = b.snapshot_from_coordinator(_wear_coordinator(_exposure(40, tp)), NOW)
        battery = b._battery(snap)
        values[name] = b.wear_for_battery(snap, battery).eur_per_dc_kwh
        problem = b.build_problem_inputs(snap).inputs.problem
        assert problem.battery.wear_eur_per_dc_kwh == pytest.approx(values[name])
    assert values["low"] < values["mid"] < values["high"]


# --- netting headroom from the resolver (#2669) ------------------------------


def _headroom(kwh, reliability="complete", source="statistics"):
    return NettingHeadroom(
        headroom_kwh=kwh,
        lower_bound_kwh=0.0,
        reliability=reliability,
        source=source,
        period_start=T0,
        period_end=T0,
        covered_from=None,
        uncovered_days=0,
        gap_days=0,
        reset_events=0,
        last_row_age_h=None,
        fallback_reason=None,
    )


def _headroom_report(headroom, totals=None, quarters=8, planned=3.0):
    snap = _snap(
        year_totals=totals or YearTotals(12.3, 0.0, "ledger", True),
        netting_headroom=headroom,
        feed_in_prices=(0.20,) * quarters,
        netting_quarters=(True,) * quarters,
        planned_export_kwh=(planned,) * quarters,
    )
    report: dict = {}
    prices = b._netting_exports(
        snap, [0.35] * quarters, [0.30] * quarters, 0, 12.0, report
    )
    return prices, report


def test_resolver_headroom_replaces_the_partial_year_zero():
    prices, report = _headroom_report(_headroom(7.0))
    # 3 kWh per quarter: quarters 0 and 1 fully, quarter 2 partly, then dry.
    assert report["headroom_kwh"] == pytest.approx(7.0)
    assert report["price_basis"][:2] == ["import", "import"]
    assert report["price_basis"][-1] == "feed_in"
    assert prices[-1] == pytest.approx(0.20)
    assert prices[0] >= 0.35 - b.NETTING_EXPORT_HAIRCUT_EUR_KWH - 1e-9


def test_unreliable_resolver_headroom_prices_every_quarter_at_feed_in():
    prices, report = _headroom_report(
        _headroom(0.0, "unreliable", "none"),
        totals=YearTotals(500.0, 0.0, "manual", False),
    )
    assert report["headroom_kwh"] == 0.0
    assert report["quarters_at_import"] == 0
    assert prices == pytest.approx([0.20] * 8)


def test_without_a_resolver_headroom_the_year_totals_decide():
    _, report = _headroom_report(
        None, totals=YearTotals(12.3, 0.0, "manual", False), planned=0.0
    )
    assert report["headroom_kwh"] == pytest.approx(12.3)
    assert report["quarters_at_import"] == 8


def test_resolver_headroom_does_not_carry_into_non_netting_quarters():
    snap = _snap(
        year_totals=YearTotals(0.0, 0.0, "ledger", True),
        netting_headroom=_headroom(100.0),
        feed_in_prices=(0.20,) * 4,
        netting_quarters=(True, False, False, False),
    )
    prices = b._netting_exports(snap, [0.35] * 4, [0.30] * 4, 0, 12.0)
    assert prices[0] >= 0.35 - b.NETTING_EXPORT_HAIRCUT_EUR_KWH - 1e-9
    assert prices[1:] == pytest.approx([0.20] * 3)


# --- per-charge net-benefit gate (solve_joint_gated) -----------------------------

from custom_components.alpha_ems_manager.ems.assets.battery import (  # noqa: E402
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import (  # noqa: E402
    InverterSpec,
)
from custom_components.alpha_ems_manager.ems.optimizer import Problem  # noqa: E402

_GATE_CAP = 10.0
_GATE_ETA = 0.95


def _gate_problem(late_price: float = 0.1115, **kw) -> Problem:
    """Cheap early steps, one late consumption block; hourly steps."""
    base = {
        "steps": 6,
        "step_h": 1.0,
        "import_price": [0.10, 0.10, 0.10, late_price, late_price, late_price],
        "export_price": [0.0] * 6,
        "load_kwh": [0.0, 0.0, 0.0, 1.0, 1.0, 1.0],
        "pv_kwh": [0.0] * 6,
        "battery": BatterySpec(
            capacity_kwh=_GATE_CAP,
            min_soc_frac=0.1,
            max_soc_frac=0.9,
            bands=(EfficiencyBand(5.0, _GATE_ETA, _GATE_ETA),),
        ),
        "inverter": InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        "soc0_kwh": 1.0,
        "min_charge_net_benefit_eur": 0.02,
    }
    base.update(kw)
    return Problem(**base)


def _grid_kwh(plan) -> float:
    return sum(s.grid_charge_kwh for s in plan.steps)


def test_marginal_net_zero_grid_charge_is_not_scheduled_and_says_why():
    p = _gate_problem()
    ungated = b.solve_joint(replace(p, min_charge_net_benefit_eur=0.0))
    assert _grid_kwh(ungated) > 0.5  # the LP does charge a near-zero-net run
    plan = b.solve_joint_gated(p)
    assert _grid_kwh(plan) == pytest.approx(0.0, abs=1e-6)
    gate = plan.charge_gate
    assert gate is not None and not gate.resolve_failed
    assert len(gate.dropped) == 1
    assert abs(gate.dropped[0][3]) < 0.02
    assert "below the minimum of 0.02 EUR" in gate.reason


def test_charge_above_the_threshold_keeps_an_identical_plan():
    p = _gate_problem(late_price=0.40)
    plan = b.solve_joint_gated(p)
    assert _grid_kwh(plan) > 1.0
    assert plan == b.solve_joint(p)
    assert plan.charge_gate is None


def test_threshold_zero_reproduces_the_old_plan_exactly():
    p = _gate_problem(min_charge_net_benefit_eur=0.0)
    assert b.solve_joint_gated(p) == b.solve_joint(p)
    assert b.solve_joint_gated(p).charge_gate is None


def test_pv_charge_is_never_blocked():
    p = _gate_problem(
        import_price=[0.30] * 6,
        pv_kwh=[3.0, 3.0, 3.0, 0.0, 0.0, 0.0],
        min_charge_net_benefit_eur=5.0,
    )
    plan = b.solve_joint_gated(p)
    assert sum(s.charge_ac_kwh for s in plan.steps) > 1.0
    assert _grid_kwh(plan) == pytest.approx(0.0, abs=1e-6)
    assert plan == b.solve_joint(p)


def test_recovery_charge_below_the_minimum_soc_is_never_blocked():
    # Start at 0.5 kWh, below the 1.0 kWh physical floor.
    p = _gate_problem(soc0_kwh=0.5, recovery_soc0_kwh=0.5)
    plan = b.solve_joint_gated(p)
    assert _grid_kwh(plan) > 0.5
    assert plan.charge_gate is None


def test_recovery_open_charge_in_blocked_steps_is_never_blocked():
    p = _gate_problem(
        block_arbitrage=True,
        recovery_grid_charge_kwh=4.0,
        emergency_floor_frac=(0.0, 0.0, 0.0, 0.5, 0.5, 0.5),
    )
    plan = b.solve_joint_gated(p)
    assert _grid_kwh(plan) > 0.5
    assert plan.charge_gate is None


# (reserve state, emergency floor per step). On-not-raised: the runtime leaves the
# problem untouched, so there is no per-step floor; on-raised: a high floor.
_RESERVE_STATES = [
    pytest.param(False, None, id="reserve-off"),
    pytest.param(True, None, id="reserve-on-not-raised"),
    pytest.param(True, (0.0, 0.0, 0.0, 0.8, 0.8, 0.8), id="reserve-on-raised"),
]


@pytest.mark.parametrize(("reserve_on", "floor"), _RESERVE_STATES)
def test_gate_across_the_emergency_reserve_states(reserve_on, floor):
    p = _gate_problem(emergency_floor_frac=floor)
    plan = b.solve_joint_gated(p)
    lo = _GATE_CAP * 0.1
    assert reserve_on in (True, False)
    if floor is None:
        # Marginal run dropped; plan consistent.
        assert plan.charge_gate is not None and plan.charge_gate.dropped
        assert _grid_kwh(plan) == pytest.approx(0.0, abs=1e-6)
        assert all(s.soc_kwh >= lo - 1e-6 for s in plan.steps)
    else:
        # The higher floor wins: the charge that reaches it is kept.
        assert plan.charge_gate is None
        assert plan == b.solve_joint(p)
        assert all(s.soc_kwh >= 8.0 - 1e-6 for s in plan.steps[3:])


def test_plan_after_a_dropped_run_is_consistent():
    p = _gate_problem(pv_kwh=[0.0, 0.5, 0.0, 0.0, 0.0, 0.0])
    plan = b.solve_joint_gated(p)
    assert plan.charge_gate is not None and plan.charge_gate.dropped
    lo = _GATE_CAP * 0.1
    soc = p.soc0_kwh
    for t, s in enumerate(plan.steps):
        assert s.soc_kwh >= lo - 1e-6
        # Energy balance of the step (no export price, no curtail).
        lhs = s.import_kwh + s.pv_used_kwh + s.discharge_ac_kwh
        rhs = p.load_kwh[t] + s.charge_ac_kwh + s.export_kwh + s.spill_kwh
        assert lhs == pytest.approx(rhs, abs=1e-5)
        # SoC path follows the charged and discharged energy.
        soc += s.charge_ac_kwh * _GATE_ETA - s.discharge_ac_kwh / _GATE_ETA
        assert s.soc_kwh == pytest.approx(soc, abs=1e-4)
    # Nothing is discharged that was never stored: no grid charge, only PV.
    stored = (p.soc0_kwh - lo) + sum(s.charge_ac_kwh for s in plan.steps) * _GATE_ETA
    delivered = sum(s.discharge_ac_kwh for s in plan.steps) / _GATE_ETA
    assert delivered <= stored + 1e-6
    assert _grid_kwh(plan) == pytest.approx(0.0, abs=1e-6)


def test_failed_resolve_keeps_the_first_plan_and_records_the_reason():
    p = _gate_problem()
    first = b.solve_joint(p)
    calls = []
    real = b.solve_joint

    def flaky(problem, *, time_limit_s=None):
        calls.append(problem)
        if len(calls) > 1:
            raise RuntimeError("boom")
        return real(problem, time_limit_s=time_limit_s)

    with patch.object(b, "solve_joint", flaky):
        plan = b.solve_joint_gated(p)
    assert len(calls) == 2  # at most one re-solve
    assert plan == first
    assert plan.charge_gate.resolve_failed is True
    assert "Re-plan failed" in plan.charge_gate.reason


def test_existing_pv_only_flags_are_merged_not_replaced():
    p = _gate_problem(pv_only_charge=(False, False, False, True, False, False))
    seen = []
    real = b.solve_joint

    def spy(problem, *, time_limit_s=None):
        seen.append(problem.pv_only_charge)
        return real(problem, time_limit_s=time_limit_s)

    with patch.object(b, "solve_joint", spy):
        b.solve_joint_gated(p)
    assert seen[0] == p.pv_only_charge
    assert seen[1][3] is True and any(seen[1][:3])


def test_snapshot_threshold_reaches_the_problem_with_a_non_default_value():
    default = b.build_problem_inputs(_snap()).inputs.problem
    custom = b.build_problem_inputs(
        _snap(min_charge_net_benefit_eur=0.07)
    ).inputs.problem
    assert default.min_charge_net_benefit_eur == pytest.approx(0.02)
    assert custom.min_charge_net_benefit_eur == pytest.approx(0.07)
    off = b.build_problem_inputs(_snap(min_charge_net_benefit_eur=0.0)).inputs.problem
    assert off.min_charge_net_benefit_eur == 0.0


def test_gate_note_is_appended_within_the_state_limit():
    from dataclasses import replace

    from custom_components.alpha_ems_manager.ems.insight.decision_text import (
        append_note,
        explain_held_at_reserve,
    )

    note = "Planned grid charge skipped: expected net benefit is below the minimum."
    base = explain_held_at_reserve("18:30")
    long = " ".join(f"Sentence {i} is here." for i in range(20))
    ex = replace(base, text_en=long, text_nl=long, text_full_en="", text_full_nl="")
    out = append_note(ex, note, note)
    assert len(out.text_en) <= 255 and out.text_en.endswith(".")
    assert out.text_full_en.endswith(note) and long in out.text_full_en
    hold = replace(
        base, text_en="Hold.", text_nl="Hold.", text_full_en="", text_full_nl=""
    )
    short = append_note(hold, note, note)
    assert short.text_en == f"Hold. {note}" == short.text_full_en


def test_cpy_reason_distinguishes_missing_exposure_and_non_dict_days():
    assert b.cpy_unavailable_reason_for(_wear_coordinator(None)) == (
        "wear_exposure_missing"
    )
    coord = _wear_coordinator(SimpleNamespace(days="x"))
    assert b.cpy_unavailable_reason_for(coord) == "wear_exposure_days_not_a_dict"
    assert b._cpy_estimate(coord) == (None, None)
    ok = _wear_coordinator(SimpleNamespace(days={"a": 1, "b": None}))
    assert b.cpy_unavailable_reason_for(ok) is None


def test_cpy_exception_is_logged_once_with_type_and_returns_none(caplog):
    b._CPY_LOGGED.clear()
    coord = _wear_coordinator(SimpleNamespace(days={}))
    with (
        patch.object(b, "cycles_per_year_estimate", side_effect=ValueError("boom")),
        caplog.at_level("WARNING", logger=b._LOGGER.name),
    ):
        for _ in range(3):
            assert b._cpy_estimate(coord) == (None, None)
    msgs = [r for r in caplog.records if "ValueError" in r.getMessage()]
    assert len(msgs) == 1


def test_settlement_assumptions_labels_a_failing_efficiency_resolver():
    def boom(_c):
        raise RuntimeError("learned battery not ready")

    with patch.object(b, "resolve_coordinator_efficiency", boom):
        out = b.settlement_assumptions(_wear_coordinator(_exposure(40, 12.0)))
    assert out["round_trip_source"] == "unresolved"
    assert out["round_trip_percent"] is None


def _coord_with_helper(state, option=10.0):
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    states = {} if state is None else {"x": SimpleNamespace(state=state)}
    hass = SimpleNamespace(
        states=SimpleNamespace(
            get=lambda _eid: states.get("x"),
        )
    )
    coord = SimpleNamespace(
        hass=hass, config=SimpleNamespace(inverter_ac_max_kw=option)
    )
    coord._inverter_ac_limit_kw = lambda: AlphaEmsCoordinator._inverter_ac_limit_kw(
        coord
    )
    return coord, AlphaEmsCoordinator


@pytest.mark.parametrize(
    ("state", "option", "expected"),
    [
        ("15 kW", 10.0, 10.0),
        ("8 kW", 10.0, 8.0),
        ("15 kW", 6.0, 6.0),
        (None, 10.0, 10.0),
        (None, 7.0, 7.0),
        ("unknown", 10.0, 10.0),
        ("unavailable", 10.0, 10.0),
        ("", 10.0, 10.0),
        ("0 kW", 10.0, 10.0),
        ("20 kW", 10.0, 10.0),
    ],
)
def test_effective_ac_limit_is_min_of_helper_and_option(state, option, expected):
    coord, cls = _coord_with_helper(state, option)
    value = cls.inverter_max_ac_kw.fget(coord)
    assert value == expected and value is not None and value <= 10.0


@pytest.mark.parametrize("state", [None, "unknown", "unavailable"])
def test_helper_only_reader_stays_none_without_a_usable_helper(state):
    coord, cls = _coord_with_helper(state)
    assert cls.inverter_helper_ac_kw.fget(coord) is None


def _quarter_coord(**over) -> SimpleNamespace:
    from custom_components.alpha_ems_manager.net_return import _quarter_floor

    cfg = SimpleNamespace(battery_capacity_kwh=10.0, plan_quarter_start_soc_anchor=True)
    base = {
        "config": cfg,
        "_quarter_key": _quarter_floor(NOW),
        "_quarter_soc_first": 49.2,
    }
    base.update(over)
    return SimpleNamespace(**base)


def test_quarter_start_soc_is_percent_times_capacity_for_the_running_quarter():
    snap = b.snapshot_from_coordinator(_quarter_coord(), NOW)
    assert snap.quarter_start_soc_kwh == pytest.approx(4.92)
    assert snap.plan_quarter_start_soc_anchor is True


@pytest.mark.parametrize(
    "over",
    [
        {"_quarter_soc_first": None},
        {"_quarter_soc_first": float("nan")},
        {"_quarter_key": None},
        {"_quarter_key": "stale"},
        {"_quarter_key": datetime(2026, 1, 1, 0, 0)},  # naive
    ],
)
def test_quarter_start_soc_is_none_when_missing_or_invalid(over):
    snap = b.snapshot_from_coordinator(_quarter_coord(**over), NOW)
    assert snap.quarter_start_soc_kwh is None


def test_quarter_start_soc_is_none_for_the_previous_quarter():
    from custom_components.alpha_ems_manager.net_return import _quarter_floor

    stale = _quarter_floor(NOW) - timedelta(minutes=15)
    snap = b.snapshot_from_coordinator(_quarter_coord(_quarter_key=stale), NOW)
    assert snap.quarter_start_soc_kwh is None


@pytest.mark.parametrize("capacity", [None, 0.0, -5.0])
def test_quarter_start_soc_is_none_without_a_usable_capacity(capacity):
    coord = _quarter_coord()
    coord.config.battery_capacity_kwh = capacity
    assert b.snapshot_from_coordinator(coord, NOW).quarter_start_soc_kwh is None


def test_quarter_anchor_option_defaults_off_in_snapshot():
    snap = b.snapshot_from_coordinator(SimpleNamespace(), NOW)
    assert snap.plan_quarter_start_soc_anchor is False
    assert snap.quarter_start_soc_kwh is None
    assert _snap().plan_quarter_start_soc_anchor is False


def test_problem_is_unchanged_by_the_quarter_start_fields_with_option_off():
    with_fields = _snap(
        soc_kwh=4.6, quarter_start_soc_kwh=4.92, plan_quarter_start_soc_anchor=False
    )
    without = _snap(soc_kwh=4.6)
    assert with_fields != without
    assert with_fields.quarter_start_soc_kwh != with_fields.soc_kwh
    a = b.build_problem_inputs(with_fields)
    c = b.build_problem_inputs(without)
    assert a.inputs is not None and c.inputs is not None
    assert a.inputs.problem == c.inputs.problem


# --- non-netting quarter without feed-in is never valued at import (#4923) ---


def _post_netting_prices(feed, exports):
    n = len(exports)
    snap = _snap(
        year_totals=YearTotals(5.0, 0.0, "statistics", False),
        feed_in_prices=tuple(feed),
        netting_quarters=(False,) * n,
    )
    return b._netting_exports(snap, [0.35] * n, list(exports), 0, 12.0)


def test_non_netting_quarter_without_feed_in_uses_its_own_export_price():
    nan = float("nan")
    out = _post_netting_prices([nan, 0.10, nan, nan], [0.06, 0.30, 0.0, 0.06])
    assert out == pytest.approx([0.06, 0.10, 0.0, 0.06])
    assert all(p < 0.35 for p in out)


def test_non_netting_quarter_without_any_value_is_zero():
    nan = float("nan")
    assert _post_netting_prices([nan, nan], [nan, 0.40]) == pytest.approx([0.0, 0.0])
