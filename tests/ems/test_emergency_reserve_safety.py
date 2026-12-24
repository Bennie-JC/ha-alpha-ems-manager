"""Safety tests of the emergency reserve, end to end with fakes (no network).

Physical limits, source failure fallback, no rapid toggling, an unreachable
reserve, real outage availability and the feature switched off.
"""

from __future__ import annotations

import dataclasses
import itertools
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager.alphaess_device import (
    FAMILIES,
    build_command,
    device_cutoff_percent,
    plan_commands,
)
from custom_components.alpha_ems_manager.const import (
    ACTION_DISCHARGE,
    CONF_EMERGENCY_RESERVE_ENABLED,
    CONF_EMERGENCY_TARGET_ANNOUNCED,
    CONF_EMERGENCY_TARGET_NORMAL,
)
from custom_components.alpha_ems_manager.control import ControlIntent
from custom_components.alpha_ems_manager.ems.emergency_reserve import runtime as rt
from custom_components.alpha_ems_manager.ems.emergency_reserve.risk import (
    RiskConfig,
    assess_risk,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.sizing import (
    size_reserve,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
    ReserveTargets,
    RiskAssessment,
    RiskLevel,
    SourceReport,
    SourceStatus,
    WarningLevel,
    WeatherWarning,
)
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems.optimizer.model import (
    recovery_shortfall_kwh,
)
from custom_components.alpha_ems_manager.ems.reserve_model import (
    rounded_cutoff_percent,
)
from custom_components.alpha_ems_manager.ems.tariffs.model import TariffRules

from .integration.conftest import requires_solver

T0 = datetime(2027, 10, 5, 0, 0, tzinfo=UTC)
NOW = T0 + timedelta(hours=10, minutes=7)
NORMAL = 0.3
MAX_AGE = timedelta(hours=6)
ON = {
    CONF_EMERGENCY_RESERVE_ENABLED: True,
    CONF_EMERGENCY_TARGET_NORMAL: NORMAL,
}


def _fc(v: float) -> ForecastSeries:
    p = (v,) * 400
    return ForecastSeries(T0, T0, 15, p, p, p)


def _inputs(*, soc_kwh: float = 5.0, min_soc: float = 0.0, max_charge_kw: float = 5.0):
    snap = b.BridgeSnapshot(
        now=NOW,
        soc_kwh=soc_kwh,
        battery_capacity_kwh=10.0,
        battery_min_soc_percent=min_soc,
        battery_max_charge_kw=max_charge_kw,
        battery_max_discharge_kw=5.0,
        battery_round_trip_efficiency_percent=90.0,
        market_prices=tuple(0.1 for _ in range(400)),
        prices_start=T0,
        load_forecast=_fc(0.2),
        pv_forecast=_fc(0.1),
        tariff=TariffRules(
            energy_tax=0.1, purchase_margin=0.015, export_adjustment=0.0182
        ),
    )
    result = b.build_problem_inputs(snap)
    assert result.inputs is not None
    return result.inputs


class _Hass:
    async def async_add_executor_job(self, fn, *args):
        return fn(*args)


def _coord(options):
    return SimpleNamespace(
        hass=_Hass(),
        entry=SimpleNamespace(data={}, options=options),
        emergency_reserve=None,
    )


def _warning(now: datetime, *, level=WarningLevel.ORANGE, hours: float = 48.0):
    return WeatherWarning(
        phenomenon="wind",
        level=level,
        valid_from=now,
        valid_to=now + timedelta(hours=hours),
        area=None,
    )


def _report(now: datetime, *warnings: WeatherWarning, status=SourceStatus.OK):
    return SourceReport(
        source_id="fake",
        status=status,
        fetched_at=now,
        max_age=MAX_AGE,
        warnings=tuple(warnings),
    )


class _Source:
    """A scripted source: a report, or an exception while ``fail`` is set."""

    source_id = "fake"

    def __init__(self, report=None):
        self.report = report
        self.fail: Exception | None = None

    async def async_fetch(self, now):
        if self.fail is not None:
            raise self.fail
        return self.report


def _use(monkeypatch, *sources):
    monkeypatch.setattr(rt, "build_sources", lambda hass, options, session: sources)


def _levels_ok(out, *, floor_frac: float, max_frac: float) -> None:
    floors = out.problem.emergency_floor_frac
    assert floors is not None
    assert all(floor_frac - 1e-9 <= f <= max_frac + 1e-9 for f in floors)


# --- physical floor and max SoC ---------------------------------------------

TARGET_SETS = (
    ReserveTargets(),
    ReserveTargets(0.0, 0.0, 0.0, 0.0, 0.0),
    ReserveTargets(0.1, 0.2, 0.5, 0.9, 1.0),
    ReserveTargets(1.0, 1.0, 1.0, 1.0, 1.0),
    ReserveTargets(0.05, 0.05, 0.95, 0.99, 1.0),
)


@pytest.mark.parametrize("level", list(RiskLevel))
@pytest.mark.parametrize("targets", TARGET_SETS)
@pytest.mark.parametrize(("physical", "max_soc"), [(0.0, 1.0), (0.1, 0.9), (0.2, 0.8)])
def test_sizing_stays_between_the_physical_floor_and_max_soc(
    level, targets, physical, max_soc
):
    starts = [T0 + timedelta(minutes=15 * i) for i in range(192)]
    assessment = RiskAssessment(
        level=level,
        reason_code="t",
        reason="t",
        window_start=T0 + timedelta(hours=3),
        window_end=T0 + timedelta(hours=9),
        expected_duration=timedelta(hours=6),
        since=T0,
    )
    floors = size_reserve(
        assessment,
        targets,
        step_starts=starts,
        load_kwh_per_step=[0.5] * len(starts),
        capacity_kwh=10.0,
        physical_floor_frac=physical,
        max_soc_frac=max_soc,
        backup_max_kw=None,
        critical_load_kw=None,
        discharge_efficiency=0.95,
    )
    assert len(floors) == len(starts)
    assert all(physical - 1e-9 <= f <= max_soc + 1e-9 for f in floors)


@requires_solver
@pytest.mark.parametrize("announced", [0.5, 0.95, 1.0])
async def test_announced_interruption_never_breaks_the_battery_limits(
    monkeypatch, announced
):
    now = NOW
    report = SourceReport(
        source_id="fake",
        status=SourceStatus.OK,
        fetched_at=now,
        max_age=MAX_AGE,
        interruptions=(
            _interruption(now + timedelta(hours=3), now + timedelta(hours=9)),
        ),
    )
    _use(monkeypatch, _Source(report))
    options = {**ON, CONF_EMERGENCY_TARGET_ANNOUNCED: announced}
    coord = _coord(options)
    inputs = _inputs()
    out = await rt.EmergencyReserveRuntime().async_prepare(coord, options, NOW, inputs)
    battery = out.problem.battery
    assert coord.emergency_reserve.risk.level is RiskLevel.ANNOUNCED
    _levels_ok(out, floor_frac=battery.min_soc_frac, max_frac=battery.max_soc_frac)
    sol = build_and_solve(out.problem)
    assert sol.status == "Optimal"
    soc = np.asarray(sol.soc_kwh)
    cap = battery.capacity_kwh
    assert np.all(soc >= battery.min_soc_frac * cap - 1e-6)
    assert np.all(soc <= battery.max_soc_frac * cap + 1e-6)


def _interruption(start: datetime, end: datetime):
    from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
        Interruption,
    )

    return Interruption(
        start=start,
        end=end,
        expected_duration=end - start,
        planned=True,
        source_id="fake",
        reference=None,
    )


# --- all sources failing or stale -------------------------------------------


async def test_failing_source_goes_stale_then_falls_back_to_the_season_level(
    monkeypatch,
):
    source = _Source(_report(T0, _warning(T0)))
    _use(monkeypatch, source)
    coord = _coord(ON)
    runtime = rt.EmergencyReserveRuntime()
    inputs = _inputs()

    out = await runtime.async_prepare(coord, ON, T0, inputs)
    assert coord.emergency_reserve.risk.level is RiskLevel.STORM
    storm_floors = out.problem.emergency_floor_frac
    assert max(storm_floors) > NORMAL

    source.fail = RuntimeError("down")
    # Younger than 2x max_age: the last level is held, the status is explicit.
    held = T0 + 2 * MAX_AGE - timedelta(minutes=1)
    out = await runtime.async_prepare(coord, ON, held, inputs)
    decision = coord.emergency_reserve
    assert decision.risk.level is RiskLevel.STORM
    assert decision.sources[0].status is SourceStatus.STALE
    assert decision.sources[0].detail == "RuntimeError"
    assert out.problem.emergency_floor_frac[0] > NORMAL
    assert len(out.problem.emergency_floor_frac) == inputs.problem.steps

    # Older than 2x max_age: the season level (normal) applies.
    gone = T0 + 2 * MAX_AGE + timedelta(minutes=1)
    out = await runtime.async_prepare(coord, ON, gone, inputs)
    decision = coord.emergency_reserve
    assert decision.risk.level is RiskLevel.NORMAL
    assert decision.risk.reason_code == "stale_source:fake"
    assert decision.sources[0].status is SourceStatus.STALE
    floors = out.problem.emergency_floor_frac
    assert floors == (floors[0],) * len(floors)
    assert floors[0] < storm_floors[0]
    # The sizing adds the (rounded) minimum SoC, then the LP floor is rounded.
    assert floors[0] == pytest.approx(NORMAL, abs=0.1)
    # The LP floor is the rounded write floor of the decided reserve.
    assert floors[0] == pytest.approx(
        rounded_cutoff_percent(round(decision.current_reserve_frac * 100.0, 6)) / 100.0
    )


@pytest.mark.parametrize(
    "status",
    [SourceStatus.ERROR, SourceStatus.UNAVAILABLE, SourceStatus.STALE],
)
def test_every_unhealthy_status_holds_two_max_ages_then_expires(status):
    report = dataclasses.replace(_report(T0, _warning(T0)), status=status)
    cfg = RiskConfig()
    at = lambda delta: assess_risk(T0 + delta, [report], None, None, cfg)  # noqa: E731
    # An unhealthy status that was last fetched in time still counts ...
    assert at(2 * MAX_AGE - timedelta(minutes=1)).level is RiskLevel.STORM
    # ... and past 2x max_age it is dropped with an explicit reason.
    expired = at(2 * MAX_AGE + timedelta(minutes=1))
    assert expired.level is RiskLevel.NORMAL
    assert "stale or unavailable" in expired.reason


def test_winter_is_the_season_level_after_the_hold_expires():
    report = _report(T0, _warning(T0))
    cold = [-2.0] * 24
    held = assess_risk(T0 + timedelta(hours=11), [report], cold, None)
    assert held.level is RiskLevel.STORM
    after = assess_risk(T0 + timedelta(hours=13), [report], cold, held)
    assert after.level is RiskLevel.WINTER


async def test_a_source_that_never_answered_is_an_explicit_error(monkeypatch):
    source = _Source()
    source.fail = TimeoutError()
    _use(monkeypatch, source)
    coord = _coord(ON)
    inputs = _inputs()
    out = await rt.EmergencyReserveRuntime().async_prepare(coord, ON, NOW, inputs)
    decision = coord.emergency_reserve
    assert decision.sources[0].status is SourceStatus.ERROR
    assert decision.risk.level is RiskLevel.NORMAL
    assert out.problem.emergency_floor_frac is not None
    assert len(out.problem.emergency_floor_frac) == inputs.problem.steps


@requires_solver
async def test_planning_still_produces_a_valid_plan_when_all_sources_fail(
    monkeypatch,
):
    from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan

    good, bad = _Source(_report(T0, _warning(T0))), _Source()
    bad.source_id = "other"
    bad.fail = RuntimeError("down")
    _use(monkeypatch, good, bad)
    coord = _coord(ON)
    runtime = rt.EmergencyReserveRuntime()
    inputs = _inputs()
    await runtime.async_prepare(coord, ON, T0, inputs)
    good.fail = RuntimeError("down")
    late = T0 + 3 * MAX_AGE
    out = await runtime.async_prepare(coord, ON, late, inputs)
    assert {s.status for s in coord.emergency_reserve.sources} <= {
        SourceStatus.STALE,
        SourceStatus.ERROR,
    }
    plan = solve_plan(out.problem)
    assert plan is not None


# --- no rapid toggling -------------------------------------------------------


async def _run_flapping(monkeypatch, *, period_on: int, steps: int):
    """Drive the cycle every 10 minutes for ``steps`` cycles."""
    source = _Source()
    _use(monkeypatch, source)
    coord = _coord(ON)
    runtime = rt.EmergencyReserveRuntime()
    inputs = _inputs()
    trace = []
    for i in range(steps):
        now = T0 + timedelta(minutes=10 * i)
        on = i % period_on == 0
        warning = (
            WeatherWarning(
                "wind",
                WarningLevel.ORANGE,
                now,
                now + timedelta(minutes=10),
                None,
            ),
        )
        source.report = _report(now, *(warning if on else ()))
        await runtime.async_prepare(coord, ON, now, inputs)
        decision = coord.emergency_reserve
        trace.append((now, decision.risk.level, decision.current_reserve_frac))
    return trace


def _changes(trace):
    return [
        (a[0], b_[0], a[1], b_[1])
        for a, b_ in itertools.pairwise(trace)
        if a[1] != b_[1]
    ]


async def test_flapping_warning_for_24_hours_does_not_oscillate(monkeypatch):
    trace = await _run_flapping(monkeypatch, period_on=2, steps=144)
    changes = _changes(trace)
    assert len(changes) <= 1
    assert trace[-1][1] is RiskLevel.STORM


async def test_a_single_blip_is_held_for_the_minimum_dwell(monkeypatch):
    # One warning blip in the first cycle, then nothing for 24 h.
    trace = await _run_flapping(monkeypatch, period_on=10_000, steps=144)
    changes = _changes(trace)
    assert len(changes) == 1
    rose, dropped = trace[0][0], changes[0][1]
    assert trace[0][1] is RiskLevel.STORM
    # Warning window of 10 minutes plus the minimum dwell.
    assert dropped - rose >= RiskConfig().min_dwell
    assert dropped - rose <= timedelta(minutes=20) + RiskConfig().min_dwell


async def test_slow_flapping_never_drops_before_the_dwell_has_passed(monkeypatch):
    # On for 10 min every 3 h: every drop comes a full dwell after the rise.
    trace = await _run_flapping(monkeypatch, period_on=18, steps=144)
    changes = _changes(trace)
    assert changes
    rises: list[datetime] = [trace[0][0]]
    for _, at, old, new in changes:
        if new > old:
            rises.append(at)
        else:
            assert at - rises[-1] >= RiskConfig().min_dwell
    assert len(changes) <= 2 * (24 // 3 + 1)


# --- unreachable reserve -----------------------------------------------------


@requires_solver
async def test_unreachable_reserve_keeps_the_lp_feasible_and_is_flagged(
    monkeypatch,
):
    _use(monkeypatch, _Source(_report(NOW, _warning(NOW))))
    coord = _coord(ON)
    inputs = _inputs(soc_kwh=0.5, max_charge_kw=0.1)
    out = await rt.EmergencyReserveRuntime().async_prepare(coord, ON, NOW, inputs)
    assert coord.emergency_reserve.risk.level is RiskLevel.STORM
    sol = build_and_solve(out.problem)
    assert sol.status == "Optimal"
    assert sol.emergency_floor_capped is True
    floors = np.asarray(sol.emergency_floor_kwh)
    assert np.all(np.asarray(sol.soc_kwh) >= floors - 1e-6)
    physical = out.problem.battery.min_soc_frac * out.problem.battery.capacity_kwh
    assert np.all(np.asarray(sol.soc_kwh) >= physical - 1e-6)


# --- real outage availability ------------------------------------------------


def _intent(floor_soc_percent: float) -> ControlIntent:
    return ControlIntent(
        action=ACTION_DISCHARGE,
        energy_ac_kwh=0.5,
        average_power_kw=0.5,
        interval_hours=1.0,
        floor_soc_percent=floor_soc_percent,
        energy_limit_bound=False,
        horizon_minutes=60,
        target_day=date(2027, 10, 5),
        start_index=3,
        built_at=NOW,
        reason="safety_test",
        policy="reserve_guard",
        policy_version=1,
    )


async def test_outage_cutoff_written_to_the_device_is_the_physical_floor(
    monkeypatch,
):
    manual_min_soc = 20.0
    _use(monkeypatch, _Source(_report(NOW, _warning(NOW))))
    coord = _coord(ON)
    inputs = _inputs(min_soc=rt.physical_floor_percent(manual_min_soc, ON))
    out = await rt.EmergencyReserveRuntime().async_prepare(coord, ON, NOW, inputs)
    decision = coord.emergency_reserve
    assert decision.risk.level is RiskLevel.STORM
    assert decision.current_reserve_frac > NORMAL

    # The same derivation the coordinator and the runner use for the floor.
    physical = rt.physical_floor_percent(manual_min_soc, ON)
    # The LP minimum is the rounded write floor of the physical floor.
    assert rounded_cutoff_percent(physical) == pytest.approx(
        out.problem.battery.min_soc_frac * 100.0
    )
    assert physical < decision.current_reserve_frac * 100.0

    steps = plan_commands(build_command(_intent(physical)))
    cutoff_key = FAMILIES[ACTION_DISCHARGE].cutoff_soc
    written = [s.value for s in steps if s.entity_id == cutoff_key]
    assert written == [float(device_cutoff_percent(physical))]
    # Never the emergency floor: the reserved energy stays usable in an outage.
    assert written[0] < decision.current_reserve_frac * 100.0

    # The confirmed-outage path of the written floor yields that same value.
    reserve_percent = decision.current_reserve_frac * 100.0
    confirmed = rt.effective_discharge_floor_percent(
        physical, reserve_percent, outage_confirmed=True
    )
    assert confirmed == physical
    outage_steps = plan_commands(build_command(_intent(confirmed)))
    outage_written = [s.value for s in outage_steps if s.entity_id == cutoff_key]
    assert outage_written == written


def _floor(protection, reserve, confirmed):
    return rt.effective_discharge_floor_percent(
        protection, reserve, outage_confirmed=confirmed
    )


def test_confirmed_outage_drops_the_floor_to_protection():
    assert _floor(20.0, 60.0, False) == 60.0
    assert _floor(20.0, 60.0, True) == 20.0


def test_grid_restored_applies_the_reserve_floor_again():
    assert _floor(20.0, 60.0, True) == 20.0
    assert _floor(20.0, 60.0, False) == 60.0


def test_suspected_or_unknown_outage_keeps_the_reserve_floor():
    for state in ("suspected", "normal", "recovering", None):
        outage = None if state is None else {"state": state}
        confirmed = (outage or {}).get("state") == "confirmed"
        assert _floor(20.0, 60.0, confirmed) == 60.0


def test_floor_never_below_protection_across_outage_transitions():
    protection = 20.0
    sequence = [
        (60.0, False),
        (60.0, True),
        (None, True),
        (10.0, True),
        (10.0, False),
        (60.0, False),
    ]
    floors = [_floor(protection, r, c) for r, c in sequence]
    assert all(f >= protection for f in floors)
    assert floors == [60.0, 20.0, 20.0, 20.0, 20.0, 60.0]


# --- feature off -------------------------------------------------------------


async def test_feature_off_plan_is_identical_to_the_baseline(monkeypatch):
    called = []
    monkeypatch.setattr(rt, "build_sources", lambda *a: called.append(a) or ())
    inputs = _inputs(min_soc=20.0)
    baseline = dataclasses.replace(inputs.problem)
    options = {CONF_EMERGENCY_RESERVE_ENABLED: False}
    coord = _coord(options)
    out = await rt.EmergencyReserveRuntime().async_prepare(coord, options, NOW, inputs)
    # Identical to the baseline apart from exactly the min-SoC recovery fields.
    assert (
        dataclasses.replace(
            out.problem, recovery_floor_frac=None, recovery_grid_charge_kwh=0.0
        )
        == baseline
    )
    assert (
        out.problem.recovery_floor_frac
        == (out.problem.battery.min_soc_frac,) * out.problem.steps
    )
    # No tariff block in the default inputs, so no recovery budget.
    assert out.problem.recovery_grid_charge_kwh == 0.0
    assert out.problem.emergency_floor_frac is None
    assert coord.emergency_reserve is None
    assert called == []
    assert rt.physical_floor_percent(20.0, options) == (
        4.0 if options.get(CONF_EMERGENCY_RESERVE_ENABLED) else 20.0
    )
    if build_and_solve is not None:
        sol = build_and_solve(out.problem)
        ref = build_and_solve(baseline)
        assert sol.objective == pytest.approx(ref.objective)
        assert np.allclose(sol.soc_kwh, ref.soc_kwh)


async def test_feature_off_min_soc_recovery_budget_under_the_tariff_block(
    monkeypatch,
):
    called = []
    monkeypatch.setattr(rt, "build_sources", lambda *a: called.append(a) or ())
    # 10 kWh battery, 20 % minimum SoC (2 kWh), start at 1 kWh: 1 kWh short.
    inputs = _inputs(soc_kwh=1.0, min_soc=20.0)
    blocked = dataclasses.replace(
        inputs.problem,
        block_arbitrage=True,
        allow_grid_charging=True,
        grid_charge_write_path=True,
    )
    inputs = dataclasses.replace(inputs, problem=blocked, fallback_problem=None)
    options = {CONF_EMERGENCY_RESERVE_ENABLED: False}
    coord = _coord(options)
    out = await rt.EmergencyReserveRuntime().async_prepare(coord, options, NOW, inputs)

    p = out.problem
    floor = (blocked.battery.min_soc_frac,) * blocked.steps
    assert p.emergency_floor_frac is None
    assert coord.emergency_reserve is None
    assert called == []
    assert p.recovery_floor_frac == floor
    # Expected value from the model helper on the untouched input problem.
    expected = recovery_shortfall_kwh(
        dataclasses.replace(blocked, recovery_floor_frac=floor)
    )
    cap = blocked.battery.capacity_kwh
    # soc0_kwh is clamped into [min, max]; the measured start SoC is 1.0 kWh.
    assert blocked.recovery_soc0_kwh == pytest.approx(1.0)
    shortfall = blocked.battery.min_soc_frac * cap - 1.0
    assert p.recovery_grid_charge_kwh > 0
    assert p.recovery_grid_charge_kwh == pytest.approx(expected)
    assert p.recovery_grid_charge_kwh <= shortfall + 1e-9


@pytest.mark.parametrize("temps", [None, [], ()])
def test_a_missing_temperature_forecast_never_raises_and_says_why(temps):
    now = datetime(2027, 10, 5, 12, 0, tzinfo=UTC)
    result = assess_risk(now, [], temps, None)
    assert result.reason_code == "no_temperature_forecast"
    assert result.level.name == "NORMAL"
