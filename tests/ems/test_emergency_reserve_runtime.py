"""Tests for the emergency reserve in the planning cycle (runtime)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager.const import (
    CONF_EMERGENCY_CALENDAR_ENTITY,
    CONF_EMERGENCY_HAS_BACKUP,
    CONF_EMERGENCY_RESERVE_ENABLED,
    CONF_EMERGENCY_TARGET_NORMAL,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve import runtime as rt
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
    Interruption,
    RiskLevel,
    SourceReport,
    SourceStatus,
)
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome
from custom_components.alpha_ems_manager.ems.tariffs.model import TariffRules

T0 = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
NOW = T0 + timedelta(hours=10, minutes=7)
ON = {
    CONF_EMERGENCY_RESERVE_ENABLED: True,
    CONF_EMERGENCY_HAS_BACKUP: True,
    CONF_EMERGENCY_TARGET_NORMAL: 0.3,
}


def _fc(v: float) -> ForecastSeries:
    p = (v,) * 400
    return ForecastSeries(T0, T0, 15, p, p, p)


def _inputs(min_soc: float = 0.0):
    snap = b.BridgeSnapshot(
        now=NOW,
        soc_kwh=5.0,
        battery_capacity_kwh=10.0,
        battery_min_soc_percent=min_soc,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_round_trip_efficiency_percent=90.0,
        market_prices=tuple(0.1 for _ in range(400)),
        prices_start=T0,
        load_forecast=_fc(0.2),
        pv_forecast=_fc(0.1),
        tariff=TariffRules(energy_tax=0.1),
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


class _Source:
    source_id = "fake"

    def __init__(self, report=None, exc=None, delay=0.0):
        self.report, self.exc, self.delay = report, exc, delay

    async def async_fetch(self, now):
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.exc:
            raise self.exc
        return self.report


def _planned(now=NOW):
    return SourceReport(
        source_id="fake",
        status=SourceStatus.OK,
        fetched_at=now,
        max_age=timedelta(hours=6),
        interruptions=(
            Interruption(
                start=now + timedelta(hours=3),
                end=now + timedelta(hours=7),
                expected_duration=timedelta(hours=4),
                planned=True,
                source_id="fake",
                reference=None,
            ),
        ),
    )


def _use(monkeypatch, *sources):
    monkeypatch.setattr(rt, "build_sources", lambda hass, options, session: sources)


def test_physical_floor_follows_the_manual_value_only_when_off():
    assert rt.physical_floor_percent(20.0, {}) == 20.0
    assert rt.physical_floor_percent(20.0, None) == 20.0
    assert (
        rt.physical_floor_percent(20.0, {CONF_EMERGENCY_RESERVE_ENABLED: False}) == 20.0
    )
    assert rt.physical_floor_percent(20.0, ON) == 0.0


async def test_feature_off_leaves_inputs_and_decision_untouched():
    inputs = _inputs(min_soc=20.0)
    coord = _coord({})
    out = await rt.EmergencyReserveRuntime().async_prepare(coord, {}, NOW, inputs)
    assert out is inputs
    assert out.problem.emergency_floor_frac is None
    assert coord.emergency_reserve is None


async def test_calendar_interruption_raises_the_floor_and_fills_the_decision(
    monkeypatch,
):
    _use(monkeypatch, _Source(_planned()))
    inputs = _inputs()
    coord = _coord(ON)
    runtime = rt.EmergencyReserveRuntime()
    out = await runtime.async_prepare(coord, ON, NOW, inputs)
    floors = out.problem.emergency_floor_frac
    assert floors is not None and len(floors) == out.problem.steps
    assert max(floors) > 0.3 and min(floors) >= 0.3 - 1e-9
    decision = coord.emergency_reserve
    assert decision.risk.level is RiskLevel.ANNOUNCED
    assert decision.risk.reason_code
    assert decision.current_reserve_frac == floors[0]
    assert decision.current_reserve_kwh == pytest.approx(floors[0] * 10.0, abs=1e-3)
    assert decision.backup_hours is not None
    assert decision.next_change_at is not None
    assert decision.next_change_frac is not None
    assert decision.sources[0].status is SourceStatus.OK
    assert decision.cost_eur is None  # before the solve


async def test_cost_is_set_after_the_solve(monkeypatch):
    from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan

    _use(monkeypatch, _Source(_planned()))
    coord = _coord(ON)
    runtime = rt.EmergencyReserveRuntime()
    inputs = await runtime.async_prepare(coord, ON, NOW, _inputs())
    plan = solve_plan(inputs.problem)
    outcome = PlannerOutcome(plan=plan, status="ok", solve_ms=50.0, trigger="initial")
    await runtime.async_finish(coord, inputs, outcome)
    assert coord.emergency_reserve.cost_eur is not None
    assert coord.emergency_reserve.cost_eur >= 0.0


@pytest.mark.parametrize(
    "source",
    [
        _Source(exc=RuntimeError("boom")),
        _Source(delay=5.0),
        _Source(report="not a report"),
    ],
)
async def test_a_failing_or_timed_out_source_never_breaks_the_cycle(
    monkeypatch, source
):
    monkeypatch.setattr(rt, "SOURCE_TIMEOUT_S", 0.01)
    _use(monkeypatch, source)
    coord = _coord(ON)
    inputs = _inputs()
    out = await rt.EmergencyReserveRuntime().async_prepare(coord, ON, NOW, inputs)
    assert out.problem.steps == inputs.problem.steps
    report = coord.emergency_reserve.sources[0]
    assert report.status is SourceStatus.ERROR
    assert coord.emergency_reserve.risk.level < RiskLevel.ANNOUNCED


async def test_a_refresher_keeps_the_last_good_report_on_failure():
    good = _Source(_planned())
    refresher = rt.SourceRefresher([good], timeout_s=0.01)
    assert (await refresher.async_refresh(NOW))[0].status is SourceStatus.OK
    good.exc = RuntimeError("down")
    again = (await refresher.async_refresh(NOW + timedelta(minutes=5)))[0]
    assert again.interruptions and again.detail == "RuntimeError"


async def test_a_sizing_error_is_contained(monkeypatch):
    _use(monkeypatch, _Source(_planned()))

    def boom(*a, **k):
        raise ValueError("bad")

    monkeypatch.setattr(rt, "size_reserve", boom)
    inputs = _inputs()
    out = await rt.EmergencyReserveRuntime().async_prepare(_coord(ON), ON, NOW, inputs)
    assert out is inputs


def test_build_sources_only_for_a_configured_calendar():
    assert rt.build_sources(None, {}, None) == []
    sources = rt.build_sources(
        None, {CONF_EMERGENCY_CALENDAR_ENTITY: "calendar.x"}, None
    )
    assert [s.source_id for s in sources] == ["calendar"]


async def test_diagnostics_section_has_no_private_values(monkeypatch):
    _use(monkeypatch, _Source(_planned()))
    coord = _coord(ON)
    await rt.EmergencyReserveRuntime().async_prepare(coord, ON, NOW, _inputs())
    section = rt.emergency_reserve_diagnostics(coord.emergency_reserve, NOW)
    assert set(section) == {
        "enabled",
        "has_backup",
        "level",
        "reason",
        "percent",
        "kwh",
        "backup_hours",
        "cost_eur",
        "next_change_at",
        "next_change_percent",
        "sources",
    }
    assert section["level"] == "announced"
    assert section["sources"] == [{"source": "fake", "status": "ok", "age_min": 0.0}]
    assert rt.emergency_reserve_diagnostics(None) == {"enabled": False}
