import importlib.util
import sys
from types import SimpleNamespace

import pytest
from twin.simulator import Context, Info, State, _Data
from twin.strategies import current_dp as cd
from twin.strategies.current_dp import CurrentDPParams, CurrentIntegration, ec


def _info(frame, tariff, step):
    return Info(_Data(frame, tariff), step, frame.index[step])


def _state(frame, step, soc=10.0):
    return State(step, frame.index[step], soc, soc / 10.0)


@pytest.fixture(scope="module")
def days(year):
    return year.loc["2025-06-10":"2025-06-13"]


def _strategy(battery, tariff, n, **kw):
    s = CurrentIntegration(CurrentDPParams(**kw))
    s.reset(Context(battery, tariff, n))
    return s


def test_adapter_never_uses_future_information(days, battery, tariff):
    """Changing everything after the decision instant (and every price beyond the day-ahead
    horizon) must not change the plan or the setpoint."""
    step = 2 * 96 + 40  # day 3, 10:00: tomorrow's prices are not published yet
    known_end = int(_Data(days, tariff).known_end[step])
    assert known_end < len(days)  # there is a future that must stay invisible
    future = days.copy()
    cols = ["load_kw", "pv_kw"]
    future.iloc[step + 1 :, [future.columns.get_loc(c) for c in cols]] *= 3.0
    future.iloc[known_end:, future.columns.get_loc("spot_eur_kwh")] = 9.0  # unpublished prices
    a = _strategy(battery, tariff, len(days), replan_every=1)
    b = _strategy(battery, tariff, len(days), replan_every=1)
    pa = a.plan(_state(days, step), _info(days, tariff, step))
    pb = b.plan(_state(future, step), _info(future, tariff, step))
    assert pa.cost_eur == pb.cost_eur
    assert [i.action for i in pa.intervals] == [i.action for i in pb.intervals]
    assert a.decide(_state(days, step), _info(days, tariff, step)) == b.decide(
        _state(future, step), _info(future, tariff, step)
    )


def test_adapter_does_use_the_known_price_horizon(days, battery, tariff):
    """Sensitivity of the test above: a changed PUBLISHED price does change the plan."""
    step = 2 * 96 + 60  # 15:00, tomorrow published
    known_end = int(_Data(days, tariff).known_end[step])
    assert known_end > step + 40
    changed = days.copy()
    changed.iloc[step + 8 : step + 16, changed.columns.get_loc("spot_eur_kwh")] = 0.9
    a = _strategy(battery, tariff, len(days))
    b = _strategy(battery, tariff, len(days))
    pa = a.plan(_state(days, step), _info(days, tariff, step))
    pb = b.plan(_state(changed, step), _info(changed, tariff, step))
    assert pa.cost_eur != pb.cost_eur


def _fake_plan(action, charge_ac=0.0, discharge_ac=0.0, grid_import=0.0):
    iv = SimpleNamespace(
        action=action, battery_charge_ac_kwh=charge_ac, battery_discharge_ac_kwh=discharge_ac, grid_import_kwh=grid_import
    )
    return SimpleNamespace(available=True, intervals=(iv,))


@pytest.fixture
def strat(battery, tariff):
    return _strategy(battery, tariff, 96)


def _live(load, pv):
    return SimpleNamespace(load_kw=load, pv_kw=pv)


def test_only_charge_and_export_are_commanded(strat, battery):
    self_cons = lambda info: info.pv_kw - info.load_kw - battery.standby_kw  # noqa: E731
    info = _live(2.0, 0.5)
    for action in (ec.ECONOMIC_ACTION_HOLD, ec.ECONOMIC_ACTION_DISCHARGE, ec.ECONOMIC_ACTION_CURTAIL, ec.ECONOMIC_ACTION_IDLE):
        # a planned "serve load" discharge must NOT be commanded: the inverter does it itself
        got = strat.setpoint_from_plan(_fake_plan(action, discharge_ac=1.0), info)
        assert got == pytest.approx(self_cons(info)), action
    assert strat.setpoint_from_plan(_fake_plan(ec.ECONOMIC_ACTION_EXPORT, discharge_ac=1.5), info) == pytest.approx(-6.0)
    assert strat.setpoint_from_plan(_fake_plan(ec.ECONOMIC_ACTION_CHARGE, charge_ac=1.0, grid_import=1.5), _live(1.0, 0.0)) > 0


def test_grid_charge_and_export_flags_disable_the_commands(battery, tariff):
    s = _strategy(battery, tariff, 96, allow_grid_charging=False, allow_battery_export=False)
    info = _live(2.0, 0.5)
    plans = (
        _fake_plan(ec.ECONOMIC_ACTION_CHARGE, charge_ac=1.0, grid_import=3.0),
        _fake_plan(ec.ECONOMIC_ACTION_EXPORT, discharge_ac=1.0),
    )
    for plan in plans:
        assert s.setpoint_from_plan(plan, info) == pytest.approx(0.5 - 2.0 - battery.standby_kw)


def test_correction_loop_may_only_reduce_grid_import(strat, battery):
    # plan: 1.0 kWh charge (4 kW) with a planned grid import of 1.2 kWh (4.8 kW), i.e. house net 0.8 kW
    plan = _fake_plan(ec.ECONOMIC_ACTION_CHARGE, charge_ac=1.0, grid_import=1.2)
    sb = battery.standby_kw
    calm = strat.setpoint_from_plan(plan, _live(0.8 - sb, 0.0))
    assert calm == pytest.approx(4.0)  # on forecast: as planned
    quiet = strat.setpoint_from_plan(plan, _live(0.0, 0.0))
    assert quiet == pytest.approx(4.0)  # less load than planned: the charge is NOT raised
    busy = strat.setpoint_from_plan(plan, _live(2.8 - sb, 0.0))
    assert busy == pytest.approx(2.0)  # more load: charge reduced, import stays at the planned 4.8 kW
    assert strat.setpoint_from_plan(plan, _live(9.0, 0.0)) == 0.0  # never negative (no discharge command)


def test_runs_end_to_end_and_only_dispatches_charge_or_export(days, battery, tariff):
    from twin.simulator import simulate

    day = days.iloc[: 2 * 96]
    s = CurrentIntegration(CurrentDPParams(replan_every=8))
    seen = []
    orig = s.setpoint_from_plan

    def spy(plan, info, k=0):
        sp = orig(plan, info, k)
        action = plan.intervals[min(k, len(plan.intervals) - 1)].action if plan is not None and plan.intervals else None
        seen.append((action, sp, info.pv_kw - info.load_kw - battery.standby_kw))
        return sp

    s.setpoint_from_plan = spy
    res = simulate(day, tariff, battery, s)
    assert len(seen) == len(day)
    for action, sp, selfcons in seen:
        if action not in (ec.ECONOMIC_ACTION_CHARGE, ec.ECONOMIC_ACTION_EXPORT):
            assert sp == pytest.approx(selfcons)
        elif action == ec.ECONOMIC_ACTION_CHARGE:
            assert sp >= 0.0
        else:
            assert sp <= 0.0
    assert s.runtime_stats()["dp_calls"] == len(day) // 8
    assert res.summary["total_cost_eur"] == res.summary["total_cost_eur"]  # finite


def _load_harness():
    path = cd.integration_shim.repo_root() / "tests" / "replay" / "harness.py"
    spec = importlib.util.spec_from_file_location("replay_harness_ref", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses resolve annotations through sys.modules
    spec.loader.exec_module(mod)
    return mod


def test_same_numbers_as_the_production_replay_harness(battery, tariff):
    """One known case: cheap night, dear evening. The adapter's solve and the harness' replay
    (reachability architecture) must agree on every figure the harness reads off the plan."""
    h = _load_harness()
    s = _strategy(battery, tariff, 96)
    limits, floor = s._limits, s._floor
    n = 40
    demands = tuple(ec.IntervalDemand(index=k, baseline_kwh=0.4, pv_kwh=0.0) for k in range(n))
    prices = tuple(
        ec.IntervalPrice(import_eur_kwh=0.08 if k < 16 else 0.45, export_eur_kwh=0.02 if k < 16 else 0.30) for k in range(n)
    )
    s.p = CurrentDPParams(min_trade_gain_eur=0.10)
    plan = s._solve(12.0, demands, prices, 96, flat_terminal=True)
    decision = h.Decision(
        limits=limits, floor_energy_kwh=floor, start_energy_kwh=12.0, demands=demands, prices=prices,
        bucket_kwh=s._bucket, minimum_trade_gain_eur=0.10, allow_grid_charging=True, allow_battery_export=True,
    )
    ref = h.replay(decision, [h.ARCH_REACHABILITY])[h.ARCH_REACHABILITY]
    assert ref.available and plan.available
    assert plan.cost_eur == pytest.approx(ref.cost_eur)
    assert plan.end_energy_dc_kwh / limits.capacity_kwh * 100 == pytest.approx(ref.end_soc_percent)
    assert sum(max(0.0, i.marginal_grid_import_kwh) for i in plan.intervals) == pytest.approx(ref.grid_purchase_kwh)
    assert sum(max(0.0, i.marginal_grid_export_kwh) for i in plan.intervals) == pytest.approx(ref.export_kwh)
    assert plan.battery_throughput_kwh == pytest.approx(ref.throughput_kwh)


def test_production_defaults():
    p = CurrentDPParams()
    assert (p.min_trade_gain_eur, p.degradation_eur_kwh, p.round_trip_efficiency_percent, p.min_soc_percent) == (0.10, 0.0, 90.0, 20.0)
    assert p.replan_every == 1


def test_shim_does_not_need_homeassistant():
    assert "custom_components.alpha_ems_manager.economic" in sys.modules
    assert getattr(sys.modules["custom_components.alpha_ems_manager"], "_twin_shim", False)


# ------------------------------------------------------------------ settings profiles (CURRENT_DP_SETTINGS.md)
def _profile_params(name, *extra):
    import argparse

    ap = argparse.ArgumentParser()
    cd.add_cli_args(ap)
    return cd.from_args(ap.parse_args(["--dp-profile", name, *extra])).p


def test_profile_production_equals_defaults():
    assert _profile_params("production") == CurrentDPParams()


def test_profile_live_p0():
    p = _profile_params("live")
    assert (p.min_trade_gain_eur, p.grid_charge_margin_eur_kwh, p.degradation_eur_kwh) == (0.20, 0.05, 0.0)
    assert p.allow_grid_charging and p.allow_battery_export and p.bucket_kwh is None
    assert p.round_trip_efficiency_percent == CurrentDPParams().round_trip_efficiency_percent


def test_profile_degradation_p1():
    p = _profile_params("degradation")
    assert (p.min_trade_gain_eur, p.grid_charge_margin_eur_kwh, p.degradation_eur_kwh) == (0.0, 0.05, 0.015)
    assert p.allow_grid_charging and p.allow_battery_export and p.bucket_kwh is None


def test_profile_fine_p2():
    p = _profile_params("fine")
    assert (p.min_trade_gain_eur, p.degradation_eur_kwh, p.bucket_kwh) == (0.0, 0.015, 0.10)
    assert p.round_trip_efficiency_percent == CurrentDPParams().round_trip_efficiency_percent


def test_profile_matched_eff_p3():
    p = _profile_params("matched-eff")
    assert (p.bucket_kwh, p.round_trip_efficiency_percent, p.degradation_eur_kwh) == (0.10, 88.0, 0.015)


def test_explicit_flag_overrides_profile():
    p = _profile_params("fine", "--dp-bucket-kwh", "0.2", "--dp-replan-every", "4", "--dp-no-export")
    assert (p.bucket_kwh, p.replan_every, p.allow_battery_export, p.degradation_eur_kwh) == (0.2, 4, False, 0.015)


def test_fine_bucket_used_without_global_leakage(battery, tariff):
    """The bucket is applied on the strategy instance after production's selector; nothing in
    ``economic`` is patched, so a later default strategy gets the production bucket again."""
    sel, build = ec.select_bucket_kwh, ec.build_physics_table
    fine = CurrentIntegration(_profile_params("fine"))
    fine.reset(Context(battery, tariff, 96))
    assert fine._bucket == 0.10 and fine._table.bucket_kwh == pytest.approx(0.10)
    prod = CurrentIntegration(_profile_params("production"))
    prod.reset(Context(battery, tariff, 96))
    assert prod._bucket == pytest.approx(0.3953, abs=1e-3)  # 10 kWh example pack
    assert ec.select_bucket_kwh is sel and ec.build_physics_table is build
