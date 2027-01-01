"""The EMS runner populates ``coordinator.insight`` after every planner run."""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.insight.snapshot import (
    InsightSnapshot,
    build_snapshot,
)
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerLoop
from custom_components.alpha_ems_manager.ems_runtime.shadow import live_targets
from custom_components.alpha_ems_manager.normalization import PowerFlows
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_ems_shadow_runner import (  # noqa: F401
    NOW,
    TZ,
    _coordinator,
    _view,
    no_registry_cache,
)

LEGACY = ({"plan_id": "legacy", "rows": []},)

pytestmark = pytest.mark.usefixtures("confirmed_tariffs", "no_registry_cache")


def _live_coordinator(steering: str, *, solver_available: bool = True):
    coord = _coordinator()
    coord.ems_shadow = ems_runner.ShadowRunner(
        loop=PlannerLoop(
            lambda p, s: __import__(
                "custom_components.alpha_ems_manager.ems.optimizer.result",
                fromlist=["solve_plan"],
            ).solve_plan(p, time_limit_s=s),
            10.0,
            lambda: 0.0,
            lambda: solver_available,
        )
    )
    coord.entry = SimpleNamespace(
        entry_id="test-entry", data={}, options={"steering": steering}
    )
    coord._execution_revisions = {}
    coord._sync_fallback_issues = MagicMock()
    coord.config.battery_throughput_cost_eur_per_kwh = 0.0
    coord.soc_kwh = 5.0
    coord.read_flows = lambda: PowerFlows(
        house_load_w=1000.0,
        pv_w=0.0,
        battery_charge_w=0.0,
        battery_discharge_w=0.0,
        grid_import_w=1000.0,
        grid_export_w=0.0,
    )
    coord.ems_live = ems_runner.LiveSelector()
    coord._restart_armed = True  # the restart gate is tested on its own
    coord.insight = build_snapshot(
        None,
        plan_start=None,
        step_h=0.25,
        import_price_now=None,
        export_price_now=None,
        active_strategy="off",
        fallback_reason=None,
        solve_time_ms=None,
        net_today_eur=None,
        net_month_eur=None,
    )
    return coord


def _cycle(coord, now=NOW, view=None):
    view = view or _view()
    asyncio.run(live_targets(coord, now, view))


def test_before_any_run_the_insight_is_off_and_empty():
    coord = _live_coordinator("ems_lp")
    insight = coord.insight
    assert insight.active_strategy == "off"
    assert insight.plan_net_cost_eur is None
    assert insight.net_today_eur is None and insight.net_month_eur is None


def test_successful_lp_run_gives_lp_and_matches_build_snapshot():
    coord = _live_coordinator("ems_lp")
    _cycle(coord)
    out = coord.ems_shadow.last_outcome
    assert out is not None and out.plan is not None
    insight = coord.insight
    assert insight.active_strategy == "lp"
    assert insight.fallback_reason is None  # lp is not a fallback
    expected = build_snapshot(
        out.plan,
        plan_start=ems_runner._quarter_floor(NOW),
        step_h=0.25,
        import_price_now=0.3 + 0.001 * (40 % 10),
        export_price_now=0.05,
        active_strategy="lp",
        fallback_reason=insight.fallback_reason,
        solve_time_ms=out.solve_ms,
        net_today_eur=None,
        net_month_eur=None,
    )
    assert insight.plan_net_cost_eur == expected.plan_net_cost_eur
    assert insight.plan_terminal_value_eur == expected.plan_terminal_value_eur
    assert insight.plan_horizon_end == expected.plan_horizon_end
    # Both terminal fields reach coordinator.insight from the problem.
    assert insight.plan_terminal_basis is not None
    assert (insight.plan_terminal_slope_eur_kwh is None) == (
        insight.plan_terminal_basis.startswith("none")
    )
    assert insight.solve_time_ms == out.solve_ms


def test_no_solver_falls_back_to_native_with_reason():
    coord = _live_coordinator("ems_lp", solver_available=False)
    _cycle(coord)
    assert coord.insight.active_strategy == "native"
    assert coord.insight.fallback_reason == "no_solver"


def test_alphaess_own_choice_gives_native():
    coord = _live_coordinator("alphaess_own")
    _cycle(coord)
    assert coord.insight.active_strategy == "native"
    assert coord.insight.fallback_reason == "steering_own"


def test_lp_failure_never_reports_dp():
    coord = _live_coordinator("ems_lp", solver_available=False)
    _cycle(coord)
    assert coord.insight.active_strategy != "dp"


def test_raising_runner_keeps_plan_fields_and_updates_strategy():
    coord = _live_coordinator("ems_lp")
    _cycle(coord)
    before = coord.insight
    assert before.plan_net_cost_eur is not None

    async def broken(c, n, v):
        raise RuntimeError("planner broke")

    coord.ems_shadow = SimpleNamespace(async_run=broken)
    targets = asyncio.run(live_targets(coord, NOW + timedelta(minutes=15), _view()))
    assert targets == ()
    after = coord.insight
    assert after.plan_net_cost_eur == before.plan_net_cost_eur
    assert after.plan_horizon_end == before.plan_horizon_end
    assert after.active_strategy == "native"
    assert after.fallback_reason == "runner_error"


def test_runner_error_before_any_plan_does_not_crash():
    coord = _live_coordinator("ems_lp")

    async def broken(c, n, v):
        raise RuntimeError("planner broke")

    coord.ems_shadow = SimpleNamespace(async_run=broken)
    _cycle(coord)
    assert coord.insight.plan_net_cost_eur is None
    assert coord.insight.active_strategy == "native"


def test_unreadable_flows_leave_totals_unknown_without_crashing():
    coord = _live_coordinator("ems_lp")

    def boom():
        raise RuntimeError("no sensor")

    coord.read_flows = boom
    _cycle(coord)
    assert coord.insight.net_today_eur is None
    assert coord.insight.active_strategy == "lp"


# -- net-return accumulator ------------------------------------------------


def _flows(grid_w: float = 1000.0, discharge_w: float = 0.0):
    """1 kW load, no PV; a discharging battery replaces the grid import."""
    return PowerFlows(
        house_load_w=1000.0,
        pv_w=0.0,
        battery_charge_w=0.0,
        battery_discharge_w=discharge_w,
        grid_import_w=grid_w,
        grid_export_w=0.0,
    )


def _step(acc, now, flows):
    return acc.add(now, flows, 5.0, (0.30, 0.05), TZ, 0.0)


def test_first_sample_is_unknown_and_pv_saving_is_counted():
    acc = ems_runner.NetReturnAccumulator()
    t = datetime(2027, 1, 5, 10, 0, tzinfo=TZ)
    assert _step(acc, t, _flows()) == (None, None)
    # 1 kW load fully covered by the battery for 15 min: saves 0.25 kWh * 0.30.
    today, month = _step(acc, t + timedelta(minutes=15), _flows(0.0, 1000.0))
    assert today == month
    assert abs(today - 0.075) < 1e-9


def test_accumulator_wear_matches_lp_rate():
    acc = ems_runner.NetReturnAccumulator()
    t = datetime(2027, 1, 5, 10, 0, tzinfo=TZ)
    wear_dc = 0.08
    # 1 kWh DC discharged in the step (4 kW for 15 min), no grid flow.
    flows = PowerFlows(
        house_load_w=4000.0,
        pv_w=0.0,
        battery_charge_w=0.0,
        battery_discharge_w=4000.0,
        grid_import_w=0.0,
        grid_export_w=0.0,
    )
    acc.add(t, flows, 5.0, (0.0, 0.0), TZ, wear_dc)
    today, _ = acc.add(t + timedelta(minutes=15), flows, 5.0, (0.0, 0.0), TZ, wear_dc)
    assert today == pytest.approx(-wear_dc * 1.0)


def test_feed_net_return_charges_the_configured_wear():
    coord = MagicMock()
    coord.config = SimpleNamespace(
        battery_round_trip_efficiency_percent=100.0,
        battery_capacity_kwh=10.0,
    )
    coord.entry = SimpleNamespace(
        data={}, options={"battery_throughput_cost_eur_per_kwh": 0.10}
    )
    coord.read_flows.return_value = _flows()
    coord.read_soc_percent.return_value = 50.0
    coord.priced_quarters.return_value = []
    runner = ems_runner.ShadowRunner.__new__(ems_runner.ShadowRunner)
    runner.net_return = ems_runner.NetReturnAccumulator()
    runner.plan_execution = MagicMock()
    runner.net_totals = (None, None)
    runner.soc_source_warned = False
    view = SimpleNamespace(tz=TZ)
    t = datetime(2027, 1, 5, 10, 0, tzinfo=TZ)
    price = (0.0, 0.0)
    coord.priced_quarters.return_value = [(t, 0.0, 0.0, 0.0)]
    runner.feed_net_return(coord, t, view)
    coord.read_flows.return_value = _flows(0.0, 4000.0)
    coord.priced_quarters.return_value = [
        (t, 0.0, *price),
        (t + timedelta(minutes=15), 0.0, *price),
    ]
    runner.feed_net_return(coord, t + timedelta(minutes=15), view)
    # The stored 0.10 is a floor well above the derived 0.055 EUR per kWh
    # throughput (default cost and cycles, 10 kWh), so it is what is charged:
    # 1 kWh DC discharge at 0.10 * (1 + 1) EUR per DC kWh
    assert runner.net_totals[0] == pytest.approx(-0.20 * 1.0)


def test_feed_net_return_failure_resets_totals_to_unknown(caplog):
    coord = MagicMock()
    coord.config = SimpleNamespace(
        battery_round_trip_efficiency_percent=100.0, battery_capacity_kwh=10.0
    )
    coord.entry = SimpleNamespace(data={}, options={})
    coord.read_flows.side_effect = RuntimeError("meter offline")
    runner = ems_runner.ShadowRunner.__new__(ems_runner.ShadowRunner)
    runner.net_return = ems_runner.NetReturnAccumulator()
    runner.plan_execution = MagicMock()
    runner.net_totals = (1.5, 2.5)
    runner.soc_source_warned = False
    with caplog.at_level(logging.DEBUG, logger=ems_runner._LOGGER.name):
        runner.feed_net_return(
            coord, datetime(2027, 1, 5, 10, 0, tzinfo=TZ), SimpleNamespace(tz=TZ)
        )
    assert runner.net_totals == (None, None)
    assert "Net-return accounting failed" in caplog.text


def test_feed_net_return_passes_the_wear_inputs_of_the_same_resolution():
    coord = MagicMock()
    coord.config = SimpleNamespace(
        battery_round_trip_efficiency_percent=100.0, battery_capacity_kwh=10.0
    )
    coord.entry = SimpleNamespace(data={}, options={})
    coord.read_flows.return_value = _flows()
    coord.read_soc_percent.return_value = 50.0
    coord.priced_quarters.return_value = []
    runner = ems_runner.ShadowRunner.__new__(ems_runner.ShadowRunner)
    runner.net_return = MagicMock()
    runner.net_return.restored = True
    runner.net_return.add.return_value = (None, None)
    runner.net_return.no_soc_source = False
    runner.plan_execution = MagicMock()
    runner.pending_quarters = []
    runner.net_totals = (None, None)
    runner.soc_source_warned = False
    runner.feed_net_return(
        coord, datetime(2027, 1, 5, 10, 0, tzinfo=TZ), SimpleNamespace(tz=TZ)
    )
    args = runner.net_return.add.call_args.args
    resolution = ems_runner.resolved_wear_dc(coord)
    assert args[5] == resolution.eur_per_dc_kwh
    assert args[-1] == ems_runner.wear_inputs_record(resolution)
    assert set(args[-1]) == {
        "cpy_est", "evidence_days", "marginal_factor", "average", "basis",
        "cpy_known",
    }  # fmt: skip


def test_unplanned_quarter_reaches_only_wear_exposure():
    from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
        UnplannedQuarter,
    )
    from custom_components.alpha_ems_manager.ems.insight.wear_exposure import (
        WearExposureState,
    )

    coord = MagicMock()
    coord.config = SimpleNamespace(
        battery_round_trip_efficiency_percent=100.0,
        battery_capacity_kwh=10.0,
        battery_power_entity=None,
    )
    coord.entry = SimpleNamespace(data={}, options={})
    coord.read_flows.return_value = _flows()
    coord.read_soc_percent.return_value = 50.0
    coord.priced_quarters.return_value = []
    coord.wear_exposure = WearExposureState()
    coord.runtime_store = None
    coord.capacity_trend = None
    coord.battery_flow_meter = None
    runner = ems_runner.ShadowRunner.__new__(ems_runner.ShadowRunner)
    runner.net_return = ems_runner.NetReturnAccumulator()
    runner.net_totals = (None, None)
    runner.soc_source_warned = False
    runner.plan_execution = MagicMock()
    runner.plan_execution.sample.return_value = None
    runner.pending_quarters = []
    t = datetime(2027, 1, 5, 10, 15, tzinfo=TZ)
    runner.plan_execution.take_unplanned.return_value = UnplannedQuarter(
        t - timedelta(minutes=15), 2.0, 14
    )
    for name in (
        "_record_closed_quarter",
        "_learn_achievable_power",
        "_update_advice",
        "_update_reserve_raise",
    ):
        setattr(runner, name, MagicMock())
    runner.feed_net_return(coord, t, SimpleNamespace(tz=TZ))
    days = coord.wear_exposure.days
    assert days["2027-01-05"]["quarters"] == 1
    # no flow meter: resolved as no_meter, so the quarter counts as missing
    assert days["2027-01-05"]["missing"] == 1
    assert not runner.pending_quarters
    for name in (
        "_record_closed_quarter",
        "_learn_achievable_power",
        "_update_advice",
        "_update_reserve_raise",
    ):
        getattr(runner, name).assert_not_called()


def test_today_resets_at_local_midnight_month_stays():
    acc = ems_runner.NetReturnAccumulator()
    t = datetime(2027, 1, 5, 23, 30, tzinfo=TZ)
    _step(acc, t, _flows())
    today, month = _step(acc, t + timedelta(minutes=15), _flows(0.0, 1000.0))
    assert today > 0 and month == today
    after_midnight = t + timedelta(minutes=45)  # 00:15 on the 6th
    today2, month2 = _step(acc, after_midnight, _flows())
    assert today2 == 0.0
    assert abs(month2 - month) < 1e-9


def test_month_resets_on_the_first_of_the_month():
    acc = ems_runner.NetReturnAccumulator()
    t = datetime(2027, 1, 31, 23, 30, tzinfo=TZ)
    _step(acc, t, _flows())
    _, month = _step(acc, t + timedelta(minutes=15), _flows(0.0, 1000.0))
    assert month > 0
    today, month2 = _step(acc, t + timedelta(minutes=45), _flows())
    assert today == 0.0 and month2 == 0.0


def test_local_midnight_uses_the_ha_timezone_not_utc():
    acc = ems_runner.NetReturnAccumulator()
    # 23:30 UTC on the 5th is already 00:30 on the 6th in Amsterdam.
    t = datetime(2027, 1, 5, 22, 30, tzinfo=ZoneInfo("UTC"))
    _step(acc, t, _flows())
    today, _ = _step(acc, t + timedelta(minutes=15), _flows(0.0, 1000.0))
    assert today > 0  # both samples are on local Jan 5 ... 23:30-23:45
    today2, _ = _step(acc, t + timedelta(minutes=45), _flows())
    assert today2 == 0.0  # 00:15 local on Jan 6


def test_long_gap_and_missing_values_are_not_integrated():
    acc = ems_runner.NetReturnAccumulator()
    t = datetime(2027, 1, 5, 10, 0, tzinfo=TZ)
    _step(acc, t, _flows())
    gap = _step(acc, t + timedelta(hours=3), _flows(0.0, 1000.0))
    assert gap == (None, None)  # no data: unknown, not 0.0
    missing = _step(acc, t + timedelta(hours=3, minutes=15), PowerFlows())
    assert missing == (None, None)
    # 3 h gap plus the 15 min with a missing value are recorded, not skipped.
    assert acc.incomplete_minutes(t + timedelta(hours=3, minutes=15), TZ) == (
        195.0,
        195.0,
    )
    assert len(acc._flows) == 0


def test_refresh_across_a_quarter_boundary_is_split_and_priced_per_quarter():
    acc = ems_runner.NetReturnAccumulator()
    t0 = datetime(2027, 1, 5, 10, 7, tzinfo=TZ)
    t1 = datetime(2027, 1, 5, 10, 22, tzinfo=TZ)
    prices = {
        datetime(2027, 1, 5, 10, 0, tzinfo=TZ): (0.30, 0.10),
        datetime(2027, 1, 5, 10, 15, tzinfo=TZ): (0.40, 0.20),
    }
    acc.add(t0, _flows(), 5.0, (0.30, 0.10), TZ, 0.0, prices)
    # 1 kW load fully covered by the battery over 15 min.
    today, _ = acc.add(t1, _flows(0.0, 1000.0), 5.0, (0.40, 0.20), TZ, 0.0, prices)
    # 8 min at 0.30 and 7 min at 0.40, 1 kW avoided import.
    expected = 1.0 * (8 / 60) * 0.30 + 1.0 * (7 / 60) * 0.40
    assert len(acc._flows) == 2
    assert abs(today - expected) < 1e-9


def test_quarter_price_seen_earlier_is_used_without_an_explicit_mapping():
    acc = ems_runner.NetReturnAccumulator()
    t0 = datetime(2027, 1, 5, 10, 7, tzinfo=TZ)
    first = {datetime(2027, 1, 5, 10, 0, tzinfo=TZ): (0.30, 0.10)}
    acc.add(t0, _flows(), 5.0, (0.30, 0.10), TZ, 0.0, first)
    later = {datetime(2027, 1, 5, 10, 15, tzinfo=TZ): (0.40, 0.20)}
    today, _ = acc.add(
        t0 + timedelta(minutes=15),
        _flows(0.0, 1000.0),
        5.0,
        (0.40, 0.20),
        TZ,
        0.0,
        later,
    )
    expected = (8 / 60) * 0.30 + (7 / 60) * 0.40
    assert abs(today - expected) < 1e-9


def test_incomplete_minutes_split_by_day_and_reset_with_the_month():
    acc = ems_runner.NetReturnAccumulator()
    t = datetime(2027, 1, 31, 23, 50, tzinfo=TZ)
    _step(acc, t, _flows())
    _step(acc, t + timedelta(minutes=20), PowerFlows())  # 00:10 on 1 Feb
    now = t + timedelta(minutes=20)
    assert acc.incomplete_minutes(now, TZ) == (10.0, 10.0)
    doc = acc.to_dict(now, TZ)
    assert doc["incomplete_minutes"] == {"2027-02-01": 10.0}  # January is dropped
    fresh = ems_runner.NetReturnAccumulator()
    assert fresh.restore(doc, now, TZ)
    assert fresh.incomplete_minutes(now, TZ) == (10.0, 10.0)


def test_unknown_soc_gives_unknown_totals():
    acc = ems_runner.NetReturnAccumulator()
    t = datetime(2027, 1, 5, 10, 0, tzinfo=TZ)
    assert acc.add(t, _flows(), None, (0.3, 0.05), TZ, 0.0) == (None, None)


def _tariff_cfg(rules_from: str):
    return SimpleNamespace(tariff_rules_from=rules_from)


def test_tariff_options_empty_date_applies_the_supplier_profile(monkeypatch):
    from custom_components.alpha_ems_manager.ems_runtime import registry_notice

    terms = registry_notice.ProfileTerms(
        purchase_margin=0.011,
        feed_in_compensation=0.002,
        feed_in_fee_per_kwh=0.003,
        feed_in_fee_fixed_month_eur=1.5,
        feed_in_floor_fraction=0.4,
        missing=(),
    )
    profile = SimpleNamespace(valid_from=date(2026, 1, 1))
    monkeypatch.setattr(
        registry_notice,
        "resolve_timeline",
        lambda cfg, tz: SimpleNamespace(
            resolutions=lambda starts: [
                SimpleNamespace(profile=profile) for _ in starts
            ],
            local_date=lambda start: start.date(),
        ),
    )
    monkeypatch.setattr(registry_notice, "profile_terms_excl_vat", lambda p: terms)
    cfg = SimpleNamespace(tariff_rules_from="", supplier_id="acme")
    opts = ems_runner._tariff_options(cfg)
    assert opts.automatic_rules is True
    assert opts.profile_terms == ((date(2026, 1, 1), 0.011, 0.002, 0.003, 1.5, 0.4),)
    assert opts.unresolved_profile_dates == ()


def test_net_return_total_ignores_the_export_price_but_not_the_soc_revaluation():
    """Only realized flows move the total; the SoC change is a separate value."""

    def run(export_price: float):
        acc = ems_runner.NetReturnAccumulator()
        t = datetime(2027, 1, 5, 10, 0, tzinfo=TZ)
        acc.add(t, _flows(), 5.0, (0.30, 0.05), TZ, 0.0)
        # Same flows, but the SoC fell from 5.0 to 4.0 kWh.
        total = acc.add(
            t + timedelta(minutes=15),
            _flows(0.0, 1000.0),
            4.0,
            (0.30, export_price),
            TZ,
            0.0,
        )
        return total, acc.snapshot_fields()

    (low_today, low_month), low = run(0.05)
    (high_today, high_month), high = run(0.50)
    assert low_today == high_today and low_month == high_month
    assert abs(low_today - 0.075) < 1e-9
    assert low["soc_revaluation_today_eur"] == pytest.approx(-1.0 * 0.05)
    assert high["soc_revaluation_today_eur"] == pytest.approx(-1.0 * 0.50)


def test_period_without_flows_is_unknown_not_zero():
    acc = ems_runner.NetReturnAccumulator()
    t = datetime(2027, 1, 5, 10, 0, tzinfo=TZ)
    assert _step(acc, t, _flows()) == (None, None)
    assert acc.snapshot_fields()["soc_revaluation_today_eur"] is None
    # A flow on the 5th; on the 6th there is nothing yet for the day.
    _step(acc, t + timedelta(minutes=15), _flows(0.0, 1000.0))
    next_day = datetime(2027, 1, 6, 0, 10, tzinfo=TZ)
    today, month = _step(acc, next_day, PowerFlows())
    assert today is None and month is not None


def test_reset_moments_change_in_the_same_call_as_the_values():
    acc = ems_runner.NetReturnAccumulator()
    t = datetime(2027, 1, 31, 23, 40, tzinfo=TZ)
    _step(acc, t, _flows())
    _step(acc, t + timedelta(minutes=5), _flows(0.0, 1000.0))
    fields = acc.snapshot_fields()
    assert fields["net_today_reset"] == datetime(2027, 1, 31, tzinfo=TZ)
    assert fields["net_month_reset"] == datetime(2027, 1, 1, tzinfo=TZ)
    # The first refresh of 1 February: values and resets move together.
    today, month = _step(acc, t + timedelta(minutes=25), _flows())
    fields = acc.snapshot_fields()
    assert fields["net_today_reset"] == datetime(2027, 2, 1, tzinfo=TZ)
    assert fields["net_month_reset"] == datetime(2027, 2, 1, tzinfo=TZ)
    assert today is not None and today == month


@pytest.mark.parametrize(
    "reason",
    [
        "steering_own",
        "lp_ok",
        "lp_recovering",
        "lp_missing",
        "lp_timeout",
        "lp_infeasible",
        "lp_error",
        "no_solver",
        "selector_error",
        "runner_error",
        "something_new",
        None,
    ],
)
def test_native_strategy_always_has_a_published_reason(reason):
    live = SimpleNamespace(chosen="alphaess_own", reason=reason)
    strategy, mapped = ems_runner.strategy_fields(live)
    assert strategy == "native"
    assert mapped in ems_runner.NG_FALLBACK_REASON_OPTIONS


@pytest.mark.parametrize("reason", ["lp_ok", "steering_own", "lp_timeout", None])
def test_lp_strategy_has_no_reason(reason):
    live = SimpleNamespace(chosen="lp", reason=reason)
    assert ems_runner.strategy_fields(live) == ("lp", None)


def test_reason_mapping_values():
    cases = {"lp_timeout": "solver_timeout", "lp_missing": "plan_missing"}
    for raw, want in cases.items():
        live = SimpleNamespace(chosen="alphaess_own", reason=raw)
        assert ems_runner.strategy_fields(live)[1] == want


def test_net_return_objects_reach_the_snapshot_fields():
    """Day and month ``NetReturn`` carry throughput and the components."""
    acc = ems_runner.NetReturnAccumulator()
    t = datetime(2027, 1, 5, 10, 0, tzinfo=TZ)
    assert acc.snapshot_fields()["net_today"] is None
    _step(acc, t, _flows())
    # Two quarters of 1 kW from the battery: 0.5 kWh DC, saves 0.5 * 0.30.
    _step(acc, t + timedelta(minutes=15), _flows(0.0, 1000.0))
    today, month = _step(acc, t + timedelta(minutes=30), _flows(0.0, 1000.0))
    fields = acc.snapshot_fields()
    net_today, net_month = fields["net_today"], fields["net_month"]
    assert net_today.throughput_dc_kwh == pytest.approx(0.5)
    assert net_month.throughput_dc_kwh == pytest.approx(0.5)
    assert net_today.import_saving_eur == pytest.approx(0.5 * 0.30)
    assert net_today.export_gain_eur == pytest.approx(0.0)
    assert net_today.wear_eur == pytest.approx(0.0)
    assert net_today.realized_eur == pytest.approx(today)
    assert net_month.realized_eur == pytest.approx(month)
    assert net_today.soc_adjust_eur == pytest.approx(
        fields["soc_revaluation_today_eur"]
    )


def test_apply_totals_sets_net_objects_and_tolerates_no_snapshot():
    acc = ems_runner.NetReturnAccumulator()
    t = datetime(2027, 1, 5, 10, 0, tzinfo=TZ)
    _step(acc, t, _flows())
    today, month = _step(acc, t + timedelta(minutes=15), _flows(0.0, 1000.0))
    coord = MagicMock()
    coord.insight = None
    ems_runner._apply_totals(coord, today, month, (0.0, 0.0), acc.snapshot_fields())
    assert coord.insight is not None  # created before the first plan
    assert coord.insight.net_today_eur == today
    coord.insight = build_snapshot(
        None,
        plan_start=None,
        step_h=0.25,
        import_price_now=None,
        export_price_now=None,
        active_strategy="off",
        fallback_reason=None,
        solve_time_ms=None,
        net_today_eur=None,
        net_month_eur=None,
    )
    ems_runner._apply_totals(coord, today, month, (0.0, 0.0), acc.snapshot_fields())
    assert coord.insight.net_today.throughput_dc_kwh == pytest.approx(0.25)
    assert coord.insight.net_month.throughput_dc_kwh == pytest.approx(0.25)


def test_terminal_share_and_breakeven_reach_the_diagnostics_insight_block(
    monkeypatch,
):
    """Real runner cycle into the real diagnostics block (non-default wear)."""
    from dataclasses import replace

    from custom_components.alpha_ems_manager.diagnostics import _insight_report

    seen: dict = {}
    real = ems_runner.build_snapshot

    def spy(*args, **kwargs):
        seen.update(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(ems_runner, "build_snapshot", spy)
    coord = _live_coordinator("ems_lp")
    coord.config.battery_throughput_cost_eur_per_kwh = 0.05
    _cycle(coord)
    slope = coord.insight.plan_terminal_slope_eur_kwh
    assert slope is not None
    # The runner forwards non-default efficiency and wear to the snapshot.
    assert seen["wear_eur_per_dc_kwh"] > 0
    assert 0 < seen["eta_discharge"] < 1.0
    # The fixture plan ends with a zero terminal value, so set one by hand; the
    # gain is read by diagnostics from the runner's stored reports.
    coord.insight = replace(coord.insight, plan_terminal_value_eur=3.0)
    coord.insight_reports = {"trading_gain": 0.25}
    block = _insight_report(coord)
    expected = (slope + seen["wear_eur_per_dc_kwh"]) / seen["eta_discharge"]
    assert block["plan_terminal_breakeven_avoided_ac_eur_kwh"] == pytest.approx(
        expected, abs=1e-6
    )
    assert block["plan_terminal_share"] == pytest.approx(12.0)
    assert block["plan_terminal_share_explanation"] is not None
    # Without a gain in the stored reports the share is absent.
    coord.insight_reports = {}
    assert _insight_report(coord)["plan_terminal_share"] is None


# -- a failed round clears the plan-only fields ------------------------------


def _fail_next_round(coord):
    """Make the planner answer ``no_solver`` (plan None, not idle)."""
    coord.ems_shadow.loop._highspy_available = lambda: False


def test_failed_round_clears_plan_fields_and_keeps_the_rest():
    coord = _live_coordinator("ems_lp")
    _cycle(coord)
    before = coord.insight
    assert before.plan_net_cost_eur is not None
    assert before.solve_time_ms is not None
    _fail_next_round(coord)
    _cycle(coord, NOW + timedelta(hours=1))
    out = coord.ems_shadow.last_outcome
    assert out.plan is None and out.status == "no_solver"
    after = coord.insight
    for name in ems_runner._PLAN_FIELDS_CLEARED:
        assert getattr(after, name) is None, name
    assert after.plan_net_cost_eur is None and after.solve_time_ms is None
    # Strategy fields follow the live selector, not the plan: not cleared.
    assert after.active_strategy == "native"
    assert after.fallback_reason == "no_solver"
    assert after.start_advice == before.start_advice
    assert after.start_advice_at == before.start_advice_at


def test_failed_round_still_refreshes_the_totals():
    coord = _live_coordinator("ems_lp")
    _cycle(coord)
    coord.insight = ems_runner.replace(
        coord.insight, net_today_eur=99.0, net_month_eur=99.0
    )
    _fail_next_round(coord)
    _cycle(coord, NOW + timedelta(hours=1))
    expected_today, expected_month = coord.ems_shadow.net_totals
    assert coord.insight.net_today_eur == expected_today
    assert coord.insight.net_month_eur == expected_month
    assert coord.insight.net_today_eur != 99.0 or expected_today == 99.0
    assert coord.insight.plan_net_cost_eur is None


def test_idle_round_keeps_every_plan_field():
    coord = _live_coordinator("ems_lp")
    _cycle(coord)
    before = coord.insight
    _cycle(coord, NOW)
    assert coord.ems_shadow.last_outcome.status == "idle"
    for name in ems_runner._PLAN_FIELDS_CLEARED:
        assert getattr(coord.insight, name) == getattr(before, name), name
    assert coord.insight.plan_net_cost_eur is not None


def test_cleared_set_covers_every_plan_only_snapshot_field():
    names = {f.name for f in dataclasses.fields(InsightSnapshot)}
    plan_only = {n for n in names if n.startswith("plan_")} | {
        "next_action",
        "next_action_reason",
        "solve_time_ms",
    }
    assert plan_only <= set(ems_runner._PLAN_FIELDS_CLEARED)
    assert set(ems_runner._PLAN_FIELDS_CLEARED) <= names
    assert all(v is None for v in ems_runner._PLAN_FIELDS_CLEARED.values())


@pytest.mark.parametrize("expected", ["weather", "learned", "legacy"])
def test_load_source_reaches_diagnostics_from_the_real_refresh(expected, monkeypatch):
    """The source the runner chose in a real cycle is what diagnostics reports."""
    from custom_components.alpha_ems_manager import diagnostics
    from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState

    coord = _live_coordinator("ems_lp")
    coord.ems_learned = LearnedState()
    if expected == "weather":
        monkeypatch.setattr(ems_runner, "_weather_load", lambda c, n, v, legacy: legacy)
    elif expected == "learned":
        coord.ems_learned = dataclasses.replace(coord.ems_learned, load=object())
        monkeypatch.setattr(ems_runner, "flex_roles", lambda roles: frozenset())
        monkeypatch.setattr(ems_runner, "learned_days", lambda *a, **k: [])
        monkeypatch.setattr(ems_runner, "history_from_days", lambda *a, **k: ())
        monkeypatch.setattr(
            ems_runner, "learned_load_series", lambda state, legacy, *a: legacy
        )
        monkeypatch.setattr(ems_runner, "_record_alignment", lambda *a: None)
    _cycle(coord)

    assert coord.ems_shadow.load_source == expected
    report = diagnostics._load_components_report(coord)
    assert report["load_source"]["source"] == expected
    assert report["load_source"]["promotion_gate_switched"] is False


def test_terminal_detail_is_shadow_only_and_reproduces_the_plan_figures(monkeypatch):
    """Mode: shadow. The plan and the dispatch targets are identical with and
    without the new snapshot inputs; the published blocks reproduce the totals."""
    real = ems_runner.build_snapshot

    def run(strip: bool):
        def spy(*args, **kwargs):
            if strip:
                kwargs.pop("terminal", None)
                kwargs.pop("soc_lo_kwh", None)
            return real(*args, **kwargs)

        monkeypatch.setattr(ems_runner, "build_snapshot", spy)
        coord = _live_coordinator("ems_lp")
        targets = asyncio.run(live_targets(coord, NOW, _view()))
        return coord, targets

    plain, plain_targets = run(strip=True)
    full, full_targets = run(strip=False)
    assert plain.insight.plan_terminal_detail is None
    assert full.ems_shadow.last_outcome.plan == plain.ems_shadow.last_outcome.plan
    assert full_targets == plain_targets
    detail = dict(full.insight.plan_terminal_detail)
    breakdown = dict(full.insight.plan_objective_breakdown)
    value = min(
        a + s * detail["x_kwh"]
        for a, s in zip(detail["intercepts_eur"], detail["slopes_eur_kwh"], strict=True)
    )
    assert full.insight.plan_terminal_value_eur == pytest.approx(value, abs=1e-6)
    assert full.insight.plan_net_cost_eur == pytest.approx(
        breakdown["import_eur"] + breakdown["export_eur"] + breakdown["wear_eur"]
    )
    assert detail["slopes_eur_kwh"][0] == full.insight.plan_terminal_slope_eur_kwh
    for key in (
        "daytype_proxy",
        "daytype_target",
        "shadow_slope_eur_kwh",
        "shadow_slope_delta_eur_kwh",
        "shadow_value_delta_eur",
        "shadow_reason",
    ):
        assert key in detail and detail[key] is None
