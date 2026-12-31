"""Tests for the emergency reserve in the planning cycle (runtime)."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager.const import (
    CONF_EMERGENCY_CALENDAR_ENTITY,
    CONF_EMERGENCY_DSO,
    CONF_EMERGENCY_LATITUDE,
    CONF_EMERGENCY_LONGITUDE,
    CONF_EMERGENCY_POSTCODE,
    CONF_EMERGENCY_RESERVE_ENABLED,
    CONF_EMERGENCY_TARGET_NORMAL,
    EXECUTION_INTENT_GRID_CHARGE,
    RESERVE_CONFIGURED,
    RESERVE_EMERGENCY,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve import runtime as rt
from custom_components.alpha_ems_manager.ems.emergency_reserve.duration import (
    expected_backup_load_kw,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
    Interruption,
    RiskLevel,
    SourceReport,
    SourceStatus,
    WarningLevel,
    WeatherWarning,
)
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems.forecast.weather import WeatherPoint
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome
from custom_components.alpha_ems_manager.ems.reserve_model import (
    rounded_cutoff_percent,
)
from custom_components.alpha_ems_manager.ems.tariffs.model import TariffRules
from custom_components.alpha_ems_manager.ems_runtime.weather_refresh import WeatherState
from custom_components.alpha_ems_manager.weather_source import WeatherFetch

T0 = datetime(2027, 10, 5, 0, 0, tzinfo=UTC)
NOW = T0 + timedelta(hours=10, minutes=7)
ON = {
    CONF_EMERGENCY_RESERVE_ENABLED: True,
    CONF_EMERGENCY_TARGET_NORMAL: 0.3,
}

STALE = {"emergency_backup_max_kw": 1.0}


def _fc(v: float) -> ForecastSeries:
    p = (v,) * 400
    return ForecastSeries(T0, T0, 15, p, p, p)


def _inputs(min_soc: float = 0.0, soc_kwh: float = 5.0, **extra):
    load = extra.pop("load_forecast", _fc(0.0))
    snap = b.BridgeSnapshot(
        now=NOW,
        soc_kwh=soc_kwh,
        battery_capacity_kwh=10.0,
        battery_min_soc_percent=min_soc,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_round_trip_efficiency_percent=90.0,
        market_prices=tuple(0.1 for _ in range(400)),
        prices_start=T0,
        load_forecast=load,
        pv_forecast=_fc(0.1),
        tariff=TariffRules(
            energy_tax=0.1, purchase_margin=0.015, export_adjustment=0.0182
        ),
        **extra,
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
    assert rt.physical_floor_percent(20.0, ON) == 10.0


def test_physical_floor_with_reserve_on_is_the_fixed_protection():
    # The cutoff read-back is never a floor input (#2985 feedback loop).
    assert rt.physical_floor_percent(20.0, ON) == 10.0
    assert rt.physical_floor_percent(90.0, ON, 30.0) == 10.0
    assert rt.physical_floor_percent(15.0, ON, 30.0) == 10.0
    assert rt.physical_floor_percent(0.0, ON) == 10.0
    assert rt.physical_floor_percent(2.0, ON) == 10.0
    assert rt.physical_floor_percent(2.0, ON, 1.0) == 10.0


def test_physical_floor_reserve_off_ignores_a_cutoff_read_back():
    assert rt.physical_floor_percent(2.0, {}, 40.0) == 10.0
    assert rt.physical_floor_percent(15.0, {}, 40.0) == 15.0


async def test_feature_off_leaves_inputs_and_decision_untouched():
    inputs = _inputs(min_soc=20.0)
    coord = _coord({})
    out = await rt.EmergencyReserveRuntime().async_prepare(coord, {}, NOW, inputs)
    assert out.problem.emergency_floor_frac is None
    assert coord.emergency_reserve is None


def _recovery_inputs(*, block=True, soc=1.0, grid=True, path=True):
    """Built through the real bridge: the LP start SoC is the measured value."""
    kinds = (EXECUTION_INTENT_GRID_CHARGE,) if path else ()
    cap = SimpleNamespace(
        max_power_kw=5.0, uncommandable_actions=(), executable_row_kinds=kinds
    )
    return _inputs(
        min_soc=20.0,
        soc_kwh=soc,
        tariffs_confirmed=not block,
        allow_grid_charging=grid,
        actuator_capability=cap,
    )


async def _off(inputs):
    return await rt.EmergencyReserveRuntime().async_prepare(_coord({}), {}, NOW, inputs)


async def test_reserve_off_block_on_fills_recovery_from_min_soc():
    out = await _off(_recovery_inputs())
    # min 20% is planned as its rounded write floor, 21% of 10 kWh = 2.1, and
    # the measured SoC is 1.0 -> 1.1 kWh shortfall; the LP start SoC itself is
    # the measured one and no LP floor is added.
    assert out.problem.soc0_kwh == pytest.approx(1.0)
    assert out.problem.recovery_grid_charge_kwh == pytest.approx(1.1)
    assert out.problem.emergency_floor_frac is None
    assert out.problem.recovery_floor_frac == (0.21,) * out.problem.steps
    fb = out.fallback_problem
    if fb is not None:
        assert fb.recovery_grid_charge_kwh == pytest.approx(1.1)
        assert fb.emergency_floor_frac is None


async def test_reserve_off_unblocked_recovery_budget_and_plan_from_measured_soc():
    from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan

    out = await _off(_recovery_inputs(block=False))
    p = out.problem
    assert p.soc0_kwh == pytest.approx(1.0)
    assert p.recovery_grid_charge_kwh == pytest.approx(1.1)
    plan = solve_plan(p)
    steps = plan.steps
    floor = 2.1
    first = next(i for i, st in enumerate(steps) if st.soc_kwh >= floor - 1e-6)
    # Reaches the floor by grid charging, never discharging or exporting below it.
    assert sum(st.grid_charge_kwh for st in steps[: first + 1]) > 0
    # The cost snapshot excludes the recovery penalty and starts from the measure.
    from custom_components.alpha_ems_manager.ems.insight.snapshot import (
        build_snapshot,
    )

    b_ = plan.breakdown
    snap = build_snapshot(
        plan,
        plan_start=NOW,
        step_h=p.step_h,
        import_price_now=0.1,
        export_price_now=0.05,
        active_strategy=None,
        fallback_reason=None,
        solve_time_ms=1.0,
        net_today_eur=None,
        net_month_eur=None,
    )
    assert snap.plan_net_cost_eur == pytest.approx(
        b_.import_eur + b_.export_eur + b_.wear_eur
    )
    from custom_components.alpha_ems_manager.ems.emergency_reserve import (
        recovery_status as rs,
    )

    status = rs.recovery_status(p)
    assert status["active"] is True
    assert status["budget_kwh"] > 0
    assert status["measured_soc_kwh"] == pytest.approx(1.0)
    assert set(status) == {
        "active",
        "charge_only",
        "budget_kwh",
        "measured_soc_kwh",
        "floor_kwh",
        "blocked_steps",
    }
    for st in steps[: first + 1]:
        assert st.discharge_ac_kwh <= 1e-6
        assert st.export_kwh <= 1e-6


@pytest.mark.parametrize("kw", [{"grid": False}, {"path": False}, {"soc": 2.1}])
async def test_reserve_off_recovery_budget_is_zero_otherwise(kw):
    out = await _off(_recovery_inputs(**kw))
    assert out.problem.recovery_grid_charge_kwh == 0.0


async def test_reserve_off_recovery_is_capped_by_max_soc():
    out = await _off(_recovery_inputs(soc=0.0))
    p = out.problem
    cap = p.battery.capacity_kwh
    assert p.recovery_grid_charge_kwh <= cap * p.battery.max_soc_frac - p.soc0_kwh


async def test_backup_hours_same_reserve_at_two_soc_values_gives_same_hours(
    monkeypatch,
):
    # AC-2: the same reserve at 40.4 % and 80 % SoC reports the same hours,
    # through the real runtime, and differs from the old energy-above-floor
    # formula (which depends on the SoC).
    _use(monkeypatch, _Source(_planned()))
    decisions = []
    for soc_kwh in (4.04, 8.0):
        coord = _coord(ON)
        await rt.EmergencyReserveRuntime().async_prepare(
            coord, ON, NOW, _inputs(load_forecast=_fc(0.2), soc_kwh=soc_kwh)
        )
        decisions.append(coord.emergency_reserve)
    low, high = decisions
    assert low.current_reserve_kwh == pytest.approx(high.current_reserve_kwh)
    assert low.backup_hours is not None and low.backup_hours > 0
    assert low.backup_hours == high.backup_hours
    assert low.usable_reserve_hours == high.usable_reserve_hours


async def test_calendar_interruption_raises_the_floor_and_fills_the_decision(
    monkeypatch,
):
    _use(monkeypatch, _Source(_planned()))
    inputs = _inputs(load_forecast=_fc(0.2))
    coord = _coord(ON)
    runtime = rt.EmergencyReserveRuntime()
    out = await runtime.async_prepare(coord, ON, NOW, inputs)
    floors = out.problem.emergency_floor_frac
    assert floors is not None and len(floors) == out.problem.steps
    assert max(floors) > 0.3 and min(floors) >= 0.3 - 1e-9
    decision = coord.emergency_reserve
    # The LP floor is the rounded write floor of the decided reserve.
    rounded = (
        rounded_cutoff_percent(round(decision.current_reserve_frac * 100.0, 6)) / 100.0
    )
    assert decision.risk.level is RiskLevel.ANNOUNCED
    assert decision.risk.reason_code
    assert floors[0] == pytest.approx(rounded)
    assert decision.current_reserve_kwh == pytest.approx(
        decision.current_reserve_frac * 10.0, abs=1e-3
    )
    assert decision.backup_hours is not None
    load_kw = expected_backup_load_kw(
        out.problem.load_kwh, 60.0 * out.problem.step_h, None
    )
    assert load_kw
    assert decision.backup_hours == round(decision.current_reserve_kwh / load_kw, 1)
    assert decision.usable_reserve_hours is not None
    assert decision.usable_reserve_hours < decision.backup_hours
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

    monkeypatch.setattr(rt, "size_reserve_with_basis", boom)
    inputs = _inputs()
    options = {**ON, **STALE}
    out = await rt.EmergencyReserveRuntime().async_prepare(
        _coord(options), options, NOW, inputs
    )
    # The degraded path runs whenever the reserve is on, whatever the old keys.
    assert out.problem.emergency_floor_frac == (0.31,) * out.problem.steps


def test_build_sources_without_a_session_only_has_the_calendar():
    assert rt.build_sources(None, {}, None) == []
    sources = rt.build_sources(
        None, {CONF_EMERGENCY_CALENDAR_ENTITY: "calendar.x"}, None
    )
    assert [s.source_id for s in sources] == ["calendar"]


def test_build_sources_registers_weather_and_outage_with_the_session():
    hass = SimpleNamespace(config=SimpleNamespace(latitude=10.0, longitude=20.0))
    session = object()
    sources = rt.build_sources(
        hass, {CONF_EMERGENCY_CALENDAR_ENTITY: "calendar.x"}, session
    )
    assert [s.source_id for s in sources] == [
        "calendar",
        "weather_warnings",
        "grid_outages",
    ]
    assert sources[1]._session is session and sources[1]._key is None
    assert sources[2]._session is session


def test_build_sources_without_a_location_skips_only_the_weather_source():
    sources = rt.build_sources(SimpleNamespace(config=None), {}, object())
    assert [s.source_id for s in sources] == ["grid_outages"]


def test_build_sources_uses_the_configured_location_and_key():
    hass = SimpleNamespace(config=SimpleNamespace(latitude=1.0, longitude=2.0))
    opts = {
        CONF_EMERGENCY_LATITUDE: 10.0,
        CONF_EMERGENCY_LONGITUDE: 20.0,
        "emergency_knmi_api_key": " k ",
    }
    weather = rt.build_sources(hass, opts, object())[0]
    assert (weather._lat, weather._lon, weather._key) == (10.0, 20.0, "k")


async def test_outage_source_is_not_configured_without_postcode_and_dso():
    outage = rt.build_sources(None, {}, object())[-1]
    report = await outage.async_fetch(NOW)
    assert report.status is SourceStatus.NOT_CONFIGURED


class _Resp:
    def __init__(self, payload):
        self.status = 200
        self.headers = {}
        self._payload = payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def read(self):
        return json.dumps(self._payload).encode()

    async def json(self, content_type=None):
        return self._payload


class _Session:
    """Routes the KNMI and Liander requests to canned payloads."""

    def __init__(self, warnings=None, outages=None, exc=None):
        self.warnings, self.outages, self.exc = warnings, outages, exc
        self.urls = []

    def get(self, url, headers=None, params=None, timeout=None):
        self.urls.append(url)
        if self.exc:
            raise self.exc
        payload = self.outages if params is not None else self.warnings
        return _Resp(payload)


def _storm_warning(level="3; Orange"):
    info = {
        "language": "nl-NL",
        "category": "Met",
        "event": "Wind",
        "severity": "Severe",
        "onset": (NOW - timedelta(hours=1)).isoformat(),
        "effective": (NOW - timedelta(hours=2)).isoformat(),
        "expires": (NOW + timedelta(hours=12)).isoformat(),
        "parameter": [
            {"valueName": "awareness_level", "value": level},
            {"valueName": "awareness_type", "value": "1; Wind"},
        ],
        "area": [
            {
                "areaDesc": "Testgebied",
                "polygon": "9.5,19.5 9.5,20.5 10.5,20.5 10.5,19.5 9.5,19.5",
            }
        ],
    }
    alert = {
        "identifier": "w1",
        "msgType": "Alert",
        "status": "Actual",
        "sent": (NOW - timedelta(hours=3)).isoformat(),
        "info": [info],
    }
    return {"warnings": [{"alert": alert}]}


def _liander_outage():
    ms = lambda dt: int(dt.timestamp() * 1000)  # noqa: E731
    return {
        "features": [
            {
                "attributes": {
                    "OBJECTID": 7,
                    "STORING_GETROFFEN_POSTCODES": "1234",
                    "STORING_DATUM_GEMELD": ms(NOW - timedelta(hours=1)),
                    "STORING_DATUM_EIND": None,
                    "STORING_DATUM_SCHATTING": ms(NOW + timedelta(hours=4)),
                    "STORING_TYPE": "Ongeplande storing",
                }
            }
        ]
    }


NET = {**ON, CONF_EMERGENCY_LATITUDE: 10.0, CONF_EMERGENCY_LONGITUDE: 20.0}


def _net_runtime(monkeypatch, session):
    monkeypatch.setattr(rt, "_shared_session", lambda hass: session)
    return rt.EmergencyReserveRuntime()


async def test_orange_storm_warning_raises_the_level_end_to_end(monkeypatch):
    session = _Session(warnings=_storm_warning(), outages={"features": []})
    coord = _coord(NET)
    out = await _net_runtime(monkeypatch, session).async_prepare(
        coord, NET, NOW, _inputs()
    )
    decision = coord.emergency_reserve
    assert decision.risk.level >= RiskLevel.ELEVATED
    assert max(out.problem.emergency_floor_frac) > 0.3
    by_id = {r.source_id: r for r in decision.sources}
    assert by_id["weather_warnings"].status is SourceStatus.OK
    assert by_id["weather_warnings"].warnings
    assert by_id["grid_outages"].status is SourceStatus.NOT_CONFIGURED


async def test_a_liander_outage_raises_the_level_end_to_end(monkeypatch):
    opts = {**NET, CONF_EMERGENCY_DSO: "liander", CONF_EMERGENCY_POSTCODE: "1234"}
    session = _Session(warnings={"warnings": []}, outages=_liander_outage())
    coord = _coord(opts)
    inputs = _inputs()
    out = await _net_runtime(monkeypatch, session).async_prepare(
        coord, opts, NOW, inputs
    )
    decision = coord.emergency_reserve
    by_id = {r.source_id: r for r in decision.sources}
    assert by_id["grid_outages"].status is SourceStatus.OK
    assert decision.risk.level > RiskLevel.NORMAL
    assert max(out.problem.emergency_floor_frac) > 0.3


async def test_raising_network_sources_report_error_and_the_cycle_continues(
    monkeypatch,
):
    opts = {**NET, CONF_EMERGENCY_DSO: "liander", CONF_EMERGENCY_POSTCODE: "1234"}
    session = _Session(exc=RuntimeError("network down"))
    coord = _coord(opts)
    inputs = _inputs()
    out = await _net_runtime(monkeypatch, session).async_prepare(
        coord, opts, NOW, inputs
    )
    assert out.problem.steps == inputs.problem.steps
    statuses = {r.source_id: r.status for r in coord.emergency_reserve.sources}
    assert statuses["weather_warnings"] is SourceStatus.ERROR
    assert statuses["grid_outages"] is SourceStatus.ERROR


class _Weather404Session(_Session):
    """The weather feed answers HTTP 404; the outage feed still works."""

    def get(self, url, headers=None, params=None, timeout=None):
        resp = super().get(url, headers, params, timeout)
        if params is None:
            resp.status = 404
        return resp


async def test_a_404_weather_source_leaves_the_reserve_computing_from_outages(
    monkeypatch,
):
    opts = {**NET, CONF_EMERGENCY_DSO: "liander", CONF_EMERGENCY_POSTCODE: "1234"}
    session = _Weather404Session(outages=_liander_outage())
    coord = _coord(opts)
    out = await _net_runtime(monkeypatch, session).async_prepare(
        coord, opts, NOW, _inputs()
    )
    decision = coord.emergency_reserve
    by_id = {r.source_id: r for r in decision.sources}
    assert by_id["weather_warnings"].status is SourceStatus.ERROR
    assert "returned HTTP 404" in by_id["weather_warnings"].detail
    assert by_id["grid_outages"].status is SourceStatus.OK
    assert decision.risk.level > RiskLevel.NORMAL
    assert max(out.problem.emergency_floor_frac) > 0.3


async def test_a_hanging_network_source_times_out_and_the_cycle_continues(
    monkeypatch,
):
    class _Hang(_Source):
        source_id = "weather_warnings"

    monkeypatch.setattr(rt, "SOURCE_TIMEOUT_S", 0.01)
    _use(monkeypatch, _Hang(delay=5.0))
    coord = _coord(NET)
    await rt.EmergencyReserveRuntime().async_prepare(coord, NET, NOW, _inputs())
    report = coord.emergency_reserve.sources[0]
    assert report.status is SourceStatus.ERROR and report.detail == "timeout"


async def test_diagnostics_section_has_no_private_values(monkeypatch):
    _use(monkeypatch, _Source(_planned()))
    coord = _coord(ON)
    await rt.EmergencyReserveRuntime().async_prepare(coord, ON, NOW, _inputs())
    section = rt.emergency_reserve_diagnostics(coord.emergency_reserve, NOW)
    assert set(section) == {
        "enabled",
        "soc_below_step_floor",
        "soc_below_level_target",
        "load_below_target_allowed",
        "minutes_below",
        "minutes_below_level_target",
        "last_at_or_above_step_floor",
        "level",
        "reason",
        "next_change_status",
        "next_change_status_reason",
        "next_change_horizon_end",
        "percent",
        "percent_basis",
        "reason_kind",
        "unavailable_sources",
        "kwh",
        "backup_hours",
        "usable_reserve_hours",
        "cost_eur",
        "next_change_at",
        "next_change_percent",
        "season",
        "sources",
        "reserve_source",
        "protection_floor_percent",
        "write_floor_percent",
        "floor_source",
        "floor_confirmed",
        "inverter_cutoff_percent",
        "inverter_cutoff_entity_class",
        "backup_reserve_readback_percent",
        "binding",
        "manual_min_soc_ignored",
        "manual_min_soc_stored_percent",
    }
    assert set(section["season"]) == {
        "mean_temp_c",
        "threshold_c",
        "weather_source",
        "basis",
        "step_levels",
        "window_start_month",
        "window_end_month",
    }
    assert section["reserve_source"] is None
    assert section["level"] == "announced"
    assert section["sources"] == [
        {"source": "fake", "status": "ok", "age_min": 0.0, "detail": None}
    ]
    assert section["next_change_status"] in {"scheduled", "no_change_planned"}
    assert section["next_change_horizon_end"] is not None
    assert rt.emergency_reserve_diagnostics(None) == {
        "enabled": False,
        "next_change_status": "reserve_unavailable",
        "next_change_status_reason": "reserve_disabled",
        "next_change_horizon_end": None,
        "manual_min_soc_ignored": None,
        "manual_min_soc_stored_percent": None,
    }
    floors = rt.emergency_reserve_diagnostics(
        coord.emergency_reserve,
        NOW,
        reserve_source="last_good",
        protection_floor_percent=10.0,
        write_floor_percent=40.0,
    )
    assert floors["reserve_source"] == "last_good"
    assert floors["protection_floor_percent"] == 10.0
    assert floors["write_floor_percent"] == 40.0


# --- The normal reserve: override, learned suggestion or configured target ---


def _suggestion(frac=0.55, source="learned", confidence=0.9):
    from custom_components.alpha_ems_manager.ems.emergency_reserve.learned import (
        ReserveSuggestion,
    )

    return ReserveSuggestion(frac, frac * 10.0, source, confidence)


def _resolve(override=None, suggestion=None, floor=0.0, cap=1.0, configured=0.3):
    return rt.resolve_normal_reserve(
        configured,
        override,
        suggestion,
        physical_floor_frac=floor,
        user_cap_frac=cap,
    )


def test_override_beats_learned_beats_configured():
    assert _resolve(40.0, _suggestion()) == rt.NormalReserve(0.4, "override", None)
    learned = _resolve(None, _suggestion())
    assert (learned.frac, learned.source, learned.confidence) == (0.55, "learned", 0.9)
    default = _resolve(None, None)
    assert (default.frac, default.source) == (0.3, "default")


def test_low_confidence_or_default_suggestion_gives_the_configured_value():
    assert _resolve(None, _suggestion(confidence=0.2)).frac == 0.3
    assert _resolve(None, _suggestion(source="default", confidence=0.0)).source == (
        "default"
    )


def test_result_is_clamped_to_floor_and_user_cap():
    assert _resolve(90.0, None, cap=0.8).frac == 0.8
    assert _resolve(5.0, None, floor=0.2).frac == 0.2
    assert _resolve(None, _suggestion(0.9), cap=0.6).frac == 0.6
    # The floor wins when the cap is below it.
    assert _resolve(50.0, None, floor=0.2, cap=0.1).frac == 0.2
    # An out-of-range override is ignored, not trusted.
    assert _resolve(150.0, None).source == "default"


def test_a_non_monotonic_result_keeps_the_configured_targets():
    configured = rt.targets_from_options({})
    low = rt.targets_with_normal(configured, rt.NormalReserve(0.35, "override", None))
    assert low.normal == 0.35 and low.winter == configured.winter
    high = rt.targets_with_normal(configured, rt.NormalReserve(0.95, "override", None))
    assert high == configured


def _capture_targets(monkeypatch):
    seen = []
    real = rt.size_reserve_with_basis

    def spy(assessment, targets, **kwargs):
        seen.append(targets)
        return real(assessment, targets, **kwargs)

    monkeypatch.setattr(rt, "size_reserve_with_basis", spy)
    return seen


async def test_the_sizing_uses_the_resolved_normal(monkeypatch):
    _use(monkeypatch)
    seen = _capture_targets(monkeypatch)
    for extra, expected in (
        ({}, 0.3),
        ({"emergency_reserve_override_percent": 35.0}, 0.35),
        ({"emergency_reserve_override_percent": 90.0}, 0.3),  # breaks monotonic
    ):
        options = {**ON, **extra}
        await rt.EmergencyReserveRuntime().async_prepare(
            _coord(options), options, NOW, _inputs()
        )
        assert seen[-1].normal == pytest.approx(expected)
        assert seen[-1].winter == rt.targets_from_options(options).winter


async def test_the_load_below_target_option_reaches_sizing_and_diagnostics(
    monkeypatch,
):
    _use(monkeypatch)
    seen = []
    real = rt.size_reserve_with_basis

    def spy(assessment, targets, **kwargs):
        seen.append(kwargs["allow_load_below_target"])
        return real(assessment, targets, **kwargs)

    monkeypatch.setattr(rt, "size_reserve_with_basis", spy)
    for extra, expected in (
        ({}, False),  # a stored entry without the key behaves as off
        ({"emergency_reserve_allow_load_below_target": False}, False),
        ({"emergency_reserve_allow_load_below_target": True}, True),
    ):
        options = {**ON, **extra}
        coord = _coord(options)
        await rt.EmergencyReserveRuntime().async_prepare(coord, options, NOW, _inputs())
        assert seen[-1] is expected
        section = rt.emergency_reserve_diagnostics(coord.emergency_reserve, NOW)
        assert section["load_below_target_allowed"] is expected


async def test_the_sizing_uses_the_learned_suggestion(monkeypatch):
    _use(monkeypatch)
    seen = _capture_targets(monkeypatch)
    coord = _coord(ON)
    coord.learned_reserve = _suggestion(0.36, confidence=0.8)
    await rt.EmergencyReserveRuntime().async_prepare(coord, ON, NOW, _inputs())
    assert seen[-1].normal == pytest.approx(0.36)
    coord.learned_reserve = _suggestion(0.36, confidence=0.1)
    await rt.EmergencyReserveRuntime().async_prepare(coord, ON, NOW, _inputs())
    assert seen[-1].normal == pytest.approx(0.3)


def test_refresh_learned_reserve_uses_the_profile_and_stays_advisory():
    import dataclasses

    from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
    from custom_components.alpha_ems_manager.ems_runtime import learned as lr

    def coord(extra, options):
        return SimpleNamespace(
            ems_learned=dataclasses.replace(LearnedState(), extra=extra),
            entry=SimpleNamespace(data={}, options=options),
            config=SimpleNamespace(battery_capacity_kwh=10.0),
            learned_reserve=None,
        )

    options = {"emergency_critical_load_kw": 0.5}
    empty = coord({}, options)
    lr.refresh_learned_reserve(empty)
    assert (empty.learned_reserve.source, empty.learned_reserve.confidence) == (
        "default",
        0.0,
    )
    seen = coord(
        {lr.OUTAGE_PROFILE_KEY: {"expected_hours": 4.0, "sample_count": 10}}, options
    )
    lr.refresh_learned_reserve(seen)
    assert seen.learned_reserve.source == "learned"
    assert seen.learned_reserve.confidence == 1.0
    assert 0.0 <= seen.learned_reserve.frac <= 1.0
    broken = coord({lr.OUTAGE_PROFILE_KEY: {"expected_hours": "x"}}, options)
    lr.refresh_learned_reserve(broken)  # never raises
    assert broken.learned_reserve is None


def _break_sizing(monkeypatch):
    def boom(*a, **k):
        raise ValueError("bad")

    monkeypatch.setattr(rt, "size_reserve_with_basis", boom)


async def _good_then_failure(monkeypatch, options=ON, later=timedelta(minutes=15)):
    _use(monkeypatch, _Source(_planned()))
    runtime = rt.EmergencyReserveRuntime()
    good = await runtime.async_prepare(_coord(options), options, NOW, _inputs())
    assert runtime.reserve_source == "fresh"
    floors = good.problem.emergency_floor_frac
    assert max(floors) > 0.3
    _break_sizing(monkeypatch)
    inputs = _inputs()
    out = await runtime.async_prepare(_coord(options), options, NOW + later, inputs)
    return runtime, floors, out, inputs


async def test_failure_after_a_good_cycle_reuses_the_last_good_floors(monkeypatch):
    runtime, floors, out, _ = await _good_then_failure(monkeypatch)
    assert runtime.reserve_source == "last_good"
    assert out.problem.emergency_floor_frac == floors[: out.problem.steps]


async def test_failure_after_the_ttl_uses_the_flat_normal_fallback(monkeypatch):
    runtime, _, out, _ = await _good_then_failure(
        monkeypatch, later=timedelta(hours=6, minutes=1)
    )
    assert runtime.reserve_source == "fallback"
    assert out.problem.emergency_floor_frac == (0.31,) * out.problem.steps


async def test_failure_on_a_first_cycle_uses_the_fallback_clamped(monkeypatch):
    _break_sizing(monkeypatch)
    options = {**ON, CONF_EMERGENCY_TARGET_NORMAL: 0.05}
    runtime = rt.EmergencyReserveRuntime()
    out = await runtime.async_prepare(
        _coord(options), options, NOW, _inputs(min_soc=20.0)
    )
    assert runtime.reserve_source == "fallback"
    assert out.problem.emergency_floor_frac == (0.21,) * out.problem.steps


async def test_failure_ignores_the_retired_backup_options(monkeypatch):
    options = {**ON, **STALE}
    runtime, _, out, inputs = await _good_then_failure(monkeypatch, options)
    assert out is not inputs
    assert runtime.reserve_source == "last_good"
    assert out.problem.emergency_floor_frac is not None


async def test_feature_off_clears_the_last_good_value(monkeypatch):
    runtime, _, _, _ = await _good_then_failure(monkeypatch)
    inputs = _inputs()
    off = await runtime.async_prepare(_coord({}), {}, NOW, inputs)
    assert off.problem.emergency_floor_frac is None
    assert runtime._last_good is None
    assert runtime.reserve_source is None
    # Re-enabling with a failing calculation never replays the old value.
    out = await runtime.async_prepare(_coord(ON), ON, NOW, _inputs())
    assert runtime.reserve_source == "fallback"
    assert out.problem.emergency_floor_frac == (0.31,) * out.problem.steps


async def test_reserve_off_leaves_the_lp_result_unchanged():
    import dataclasses

    from custom_components.alpha_ems_manager.ems.optimizer import solve_plan

    # No block: the shortfall is recovered too (interim, until the bridge
    # passes the unclamped start SoC): the gap is charged in step 0.
    inputs = _recovery_inputs(block=False)
    out = await _off(inputs)
    assert out.problem.recovery_grid_charge_kwh == pytest.approx(1.1)
    after = solve_plan(out.problem)
    assert after.steps[0].charge_ac_kwh >= 1.1 - 1e-6
    assert min(s.soc_kwh for s in after.steps) >= 2.0 - 1e-6
    # Block on: only the recovery fields differ; start SoC and floors stay.
    blocked = _recovery_inputs()
    out = await _off(blocked)
    expected = dataclasses.replace(
        blocked.problem,
        recovery_floor_frac=out.problem.recovery_floor_frac,
        recovery_grid_charge_kwh=out.problem.recovery_grid_charge_kwh,
    )
    assert out.problem == expected
    assert out.problem.recovery_grid_charge_kwh > 0


# --- the inverter's own discharge cutoff as the physical floor input ---------

_RAISED = {**ON, CONF_EMERGENCY_TARGET_NORMAL: 0.5}  # on, reserve above the floor
_STATES = {"off": {}, "on_not_raised": ON, "on_raised": _RAISED}


_H = 10.0  # OWNER_PROTECTION_FLOOR_PERCENT


def _reference_percent(configured, device, reserve_on):
    """The floor percent: the fixed protection, never the cutoff read-back."""
    if reserve_on:
        return _H
    return max(configured, _H)


@pytest.mark.parametrize("state", sorted(_STATES))
@pytest.mark.parametrize("configured", [2.0, 4.0, 10.0, 15.0, 30.0])
@pytest.mark.parametrize("device", [None, 1.0, 4.0, 10.0, 12.0, 30.0])
def test_physical_floor_percent_ignores_the_cutoff_over_the_grid(
    state, configured, device
):
    expected = _reference_percent(configured, device, state != "off")
    floor = rt.physical_floor(configured, _STATES[state], device)
    assert floor.percent == expected
    assert rt.physical_floor_percent(configured, _STATES[state], device) == expected


@pytest.mark.parametrize(
    ("configured", "device", "percent", "binding", "source", "confirmed"),
    [
        (15.0, None, 15.0, "configured_min", "default", False),
        (2.0, None, 10.0, "configured_min", "default", False),
        (2.0, 30.0, 10.0, "hard_minimum", "hard_minimum", True),
        (2.0, 1.0, 10.0, "hard_minimum", "hard_minimum", True),
        (15.0, 30.0, 15.0, "configured_min", "configured_minimum", True),
        (15.0, 10.0, 15.0, "configured_min", "configured_minimum", True),
        (10.0, 10.0, 10.0, "configured_min", "configured_minimum", True),
    ],
)
def test_physical_floor_binding_and_source_reserve_off(
    configured, device, percent, binding, source, confirmed
):
    floor = rt.physical_floor(configured, _STATES["off"], device)
    assert (floor.percent, floor.binding, floor.source, floor.confirmed) == (
        percent,
        binding,
        source,
        confirmed,
    )


@pytest.mark.parametrize("state", ["on_not_raised", "on_raised"])
@pytest.mark.parametrize("configured", [2.0, 15.0])
@pytest.mark.parametrize(
    ("device", "percent", "binding", "source", "confirmed"),
    [
        (None, 10.0, "hard_minimum", "default", False),
        (1.0, 10.0, "hard_minimum", "hard_minimum", True),
        (10.0, 10.0, "hard_minimum", "hard_minimum", True),
        (30.0, 10.0, "hard_minimum", "hard_minimum", True),
    ],
)
def test_physical_floor_binding_and_source_reserve_on(
    state, configured, device, percent, binding, source, confirmed
):
    floor = rt.physical_floor(configured, _STATES[state], device)
    assert (floor.percent, floor.binding, floor.source, floor.confirmed) == (
        percent,
        binding,
        source,
        confirmed,
    )


@pytest.mark.parametrize("configured", [2.0, 15.0, 30.0])
@pytest.mark.parametrize("device", [None, 1.0, 10.0, 30.0])
def test_on_not_raised_and_on_raised_agree(configured, device):
    assert rt.physical_floor(configured, ON, device) == rt.physical_floor(
        configured, _RAISED, device
    )


def test_inverter_register_source_only_when_the_cutoff_binds():
    for state in _STATES.values():
        for configured in (2.0, 4.0, 10.0, 15.0, 30.0):
            for device in (None, 1.0, 4.0, 10.0, 12.0, 30.0):
                f = rt.physical_floor(configured, state, device)
                assert (f.source == "inverter_register") == (
                    f.binding == "inverter_cutoff"
                )


def test_missing_register_keeps_the_previous_floor_per_state():
    assert rt.physical_floor(2.0, {}, None).percent == 10.0
    assert rt.physical_floor(2.0, ON, None).percent == 10.0
    assert rt.physical_floor(20.0, ON, None).percent == 10.0


@pytest.mark.parametrize(
    ("enabled", "source"),
    [(False, None), (True, _Source(None)), (True, _Source(_planned()))],
    ids=["off", "on-not-raised", "on-raised"],
)
async def test_retired_backup_options_are_ignored_by_the_reserve(
    monkeypatch, enabled, source
):
    # Stale old keys (no backup, a 1 kW cap) must not change the sizing.
    monkeypatch.setattr(rt, "build_sources", lambda hass, options, session: (source,))
    options = {**ON, **STALE, CONF_EMERGENCY_RESERVE_ENABLED: enabled}
    coord = _coord(options)
    out = await rt.EmergencyReserveRuntime().async_prepare(
        coord, options, NOW, _inputs(min_soc=20.0)
    )
    floors = out.problem.emergency_floor_frac
    if not enabled:
        assert floors is None
        assert coord.emergency_reserve is None
        return
    assert max(floors) >= 0.3  # normal target; the higher floor wins when raised
    if source.report is not None:
        assert max(floors) > 0.3  # backup-sized, not capped at 1 kW
    assert out.problem.battery.min_soc_frac == pytest.approx(0.21)


@pytest.mark.parametrize("state", ["off", "on_not_raised", "on_raised"])
@pytest.mark.parametrize("critical", [2.0, None])
async def test_outage_layer_releases_the_reserve_to_the_physical_floor(
    monkeypatch, state, critical
):
    sources = (_Source(_planned()),) if state == "on_raised" else ()
    _use(monkeypatch, *sources)
    options = {} if state == "off" else dict(ON)
    if state == "on_not_raised":
        options[CONF_EMERGENCY_TARGET_NORMAL] = 0.0
    if critical is not None:
        options["emergency_critical_load_kw"] = critical
    inputs = _inputs(min_soc=10.0, soc_kwh=5.0)
    coord = _coord(options)
    out = await rt.EmergencyReserveRuntime().async_prepare(coord, options, NOW, inputs)
    decision = coord.emergency_reserve
    if state == "off":
        assert decision is None
        return
    floors = out.problem.emergency_floor_frac
    raised = floors is not None and max(floors) > 0.1 + 1e-9
    assert raised is (state == "on_raised")
    if critical is None:
        assert decision.outage_available_kwh is None
        assert decision.outage_hours is None
        return
    eta = out.problem.battery.bands[0].eta_discharge
    # Only the protection floor (10 %) counts, never the economic floor.
    expected = (0.5 - 0.10) * 10.0 * eta
    assert decision.outage_available_kwh == pytest.approx(expected, abs=1e-3)
    assert decision.outage_hours == pytest.approx(expected / critical, abs=0.06)


def _weather(temp: float, *, slot: str = "primary", start=NOW):
    points = tuple(
        WeatherPoint(
            time=start + timedelta(hours=h),
            temperature_c=temp,
            temperature_low_c=None,
            humidity_pct=None,
            cloud_pct=None,
            precip_mm=None,
        )
        for h in range(24)
    )
    fetch = WeatherFetch("weather.x", "hourly", NOW, points, None)
    return WeatherState(**{slot: fetch})


@pytest.fixture
def cold_forecast():
    return _weather(2.0)


@pytest.fixture
def mild_forecast():
    return _weather(12.0)


async def _decision(monkeypatch, options, weather, *sources):
    _use(monkeypatch, *sources)
    coord = _coord(options)
    coord.weather = weather
    out = await rt.EmergencyReserveRuntime().async_prepare(
        coord, options, NOW, _inputs()
    )
    return coord.emergency_reserve, out


@pytest.mark.parametrize("state", ["off", "on", "on_raised"])
async def test_cold_forecast_makes_the_runtime_assessment_winter(
    monkeypatch, cold_forecast, state
):
    options = {**ON, CONF_EMERGENCY_RESERVE_ENABLED: state != "off"}
    sources = (_Source(_planned()),) if state == "on_raised" else ()
    decision, _ = await _decision(monkeypatch, options, cold_forecast, *sources)
    if state == "off":
        assert decision is None
    elif state == "on":
        assert decision.risk.level is RiskLevel.WINTER
        assert decision.risk.reason_code == "winter"
        assert decision.current_reserve_frac > 0.3  # above the normal target
    else:
        assert decision.risk.level is RiskLevel.ANNOUNCED


@pytest.mark.parametrize("state", ["off", "on", "on_raised"])
async def test_mild_forecast_keeps_the_runtime_assessment_normal(
    monkeypatch, mild_forecast, state
):
    options = {**ON, CONF_EMERGENCY_RESERVE_ENABLED: state != "off"}
    sources = (_Source(_planned()),) if state == "on_raised" else ()
    decision, _ = await _decision(monkeypatch, options, mild_forecast, *sources)
    if state == "off":
        assert decision is None
    elif state == "on":
        assert decision.risk.level is RiskLevel.NORMAL
        assert decision.risk.reason_code == "normal"
    else:
        assert decision.risk.level is RiskLevel.ANNOUNCED


async def test_secondary_forecast_is_used_when_the_primary_is_missing(
    monkeypatch,
):
    weather = _weather(2.0, slot="secondary")
    decision, _ = await _decision(monkeypatch, ON, weather)
    assert decision.risk.level is RiskLevel.WINTER


@pytest.mark.parametrize(
    "weather", [None, WeatherState(), _weather(2.0, start=NOW - timedelta(days=3))]
)
async def test_no_usable_forecast_keeps_normal_with_a_visible_reason(
    monkeypatch, weather
):
    decision, _ = await _decision(monkeypatch, ON, weather)
    assert decision.risk.level is RiskLevel.NORMAL
    assert decision.risk.reason_code == "no_temperature_forecast"


class _OwnBudget(_Source):
    timeout_s = 5.0


async def test_a_source_with_its_own_budget_outlives_the_default_timeout():
    # The refresher default (0.01 s) would cancel this fetch; the source's
    # own, larger budget lets it finish (issue 2150).
    refresher = rt.SourceRefresher([_OwnBudget(_planned(), delay=0.05)], timeout_s=0.01)
    assert (await refresher.async_refresh(NOW))[0].status is SourceStatus.OK


async def test_a_source_without_a_budget_still_uses_the_default_timeout():
    refresher = rt.SourceRefresher([_Source(_planned(), delay=0.5)], timeout_s=0.01)
    report = (await refresher.async_refresh(NOW))[0]
    assert report.status is SourceStatus.ERROR and report.detail == "timeout"


async def test_the_outer_cap_keeps_the_last_good_report_with_cause_timeout():
    class _Capped(_OwnBudget):
        timeout_s = 0.01

    src = _Capped(_planned())
    refresher = rt.SourceRefresher([src], timeout_s=5.0)
    assert (await refresher.async_refresh(NOW))[0].status is SourceStatus.OK
    src.delay = 5.0
    again = (await refresher.async_refresh(NOW + timedelta(minutes=5)))[0]
    assert again.interruptions and again.detail == "timeout"
    assert again.status is not SourceStatus.OK


async def test_a_source_hanging_forever_is_ended_by_its_outer_cap():
    class _Forever(_OwnBudget):
        timeout_s = 0.02

    refresher = rt.SourceRefresher([_Forever(delay=3600.0)], timeout_s=5.0)
    report = await asyncio.wait_for(refresher.async_refresh(NOW), timeout=2.0)
    assert report[0].status is SourceStatus.ERROR and report[0].detail == "timeout"


class _Failing(_Source):
    source_id = "weather_warnings"


@pytest.mark.parametrize("state", ["off", "on_not_raised", "on_raised"])
async def test_a_failing_source_never_raises_the_floors(monkeypatch, state):
    """A source outage is a health label: floors equal those of a healthy run.

    The reason codes themselves are pinned in test_emergency_reserve_risk.py
    (test_never_fetched_source_is_unavailable_not_stale).
    """
    options = {
        "off": {},
        "on_not_raised": {**ON, CONF_EMERGENCY_TARGET_NORMAL: 0.0},
        "on_raised": ON,
    }[state]
    healthy = [] if state != "on_raised" else [_Source(_planned())]
    runs = []
    for sources in (healthy, [*healthy, _Failing(exc=RuntimeError("boom"))]):
        _use(monkeypatch, *sources)
        coord = _coord(options)
        out = await rt.EmergencyReserveRuntime().async_prepare(
            coord, options, NOW, _inputs()
        )
        runs.append((coord.emergency_reserve, out))
    (base, base_out), (failed, failed_out) = runs
    if state == "off":
        assert base is None and failed is None
        assert base_out.problem.emergency_floor_frac is None
        assert failed_out.problem.emergency_floor_frac is None
        return
    assert failed.floor_frac_per_step == base.floor_frac_per_step
    section = rt.emergency_reserve_diagnostics(failed, NOW)
    assert section["unavailable_sources"] == ["weather_warnings"]
    if state == "on_not_raised":
        assert failed.risk.level is RiskLevel.NORMAL
        assert failed.risk.reason_code == "source_unavailable:weather_warnings"
        assert section["reason_kind"] == "source_status"
        assert set(failed.floor_frac_per_step) == {
            base_out.problem.battery.min_soc_frac
        }
        assert section["percent_basis"] == base.percent_basis
    else:
        # The healthy planned interruption drives the reason; the failing
        # source only shows up in unavailable_sources.
        assert section["reason_kind"] == "risk"
        assert failed.risk.level is RiskLevel.ANNOUNCED
        assert max(failed.floor_frac_per_step) > 0.0
        assert section["percent_basis"] == base.percent_basis
        assert section["percent_basis"] in {"target", "load", "floor", "cap"}


async def test_failing_source_does_not_lift_the_normal_floors(monkeypatch):
    healthy = []
    peaks = []
    for sources in (healthy, [_Failing(exc=RuntimeError("boom"))]):
        _use(monkeypatch, *sources)
        coord = _coord(ON)
        await rt.EmergencyReserveRuntime().async_prepare(coord, ON, NOW, _inputs())
        peaks.append(max(coord.emergency_reserve.floor_frac_per_step))
    assert peaks[1] <= peaks[0]


def _tick(minutes: int) -> datetime:
    return T0 + timedelta(hours=2, minutes=minutes)


def test_shortfall_tracker_accumulates_tick_time_and_resets():
    tracker = rt._ShortfallTracker()
    # Step floor 14 %, level target 30 %, SoC 20 %: below target, not below floor.
    first = tracker.update(_tick(0), 0.20, 0.14, 0.30)
    assert (first.below_step_floor, first.below_level_target) == (False, True)
    assert first.minutes_below == 0.0 and first.minutes_below_level_target == 0.0
    assert first.last_at_or_above_step_floor == _tick(0)
    second = tracker.update(_tick(15), 0.20, 0.14, 0.30)
    assert second.minutes_below == 0.0 and second.minutes_below_level_target == 15.0
    # SoC drops below the floor: the whole interval since the last tick counts.
    third = tracker.update(_tick(40), 0.10, 0.14, 0.30)
    assert third.below_step_floor and third.minutes_below == 25.0
    assert third.minutes_below_level_target == 40.0
    fourth = tracker.update(_tick(55), 0.10, 0.14, 0.30)
    assert fourth.minutes_below == 40.0 and fourth.minutes_below_level_target == 55.0
    assert fourth.last_at_or_above_step_floor == _tick(15)
    # A tick that does not move forward adds nothing.
    same = tracker.update(_tick(55), 0.10, 0.14, 0.30)
    assert same.minutes_below == 40.0
    # At or above resets (equal counts as at or above).
    back = tracker.update(_tick(70), 0.30, 0.14, 0.30)
    assert not back.below_step_floor and not back.below_level_target
    assert back.minutes_below == 0.0 and back.minutes_below_level_target == 0.0
    assert back.last_at_or_above_step_floor == _tick(70)


@pytest.mark.parametrize(
    ("state", "options", "min_soc", "floor", "expect_floor", "expect_target"),
    [
        ("off", {}, 0.0, 0.14, None, None),
        ("on_not_raised", ON, 0.14, 0.14, False, True),
        ("on_raised", ON, 0.05, 0.25, True, True),
    ],
)
async def test_runtime_reports_soc_against_step_floor_and_level_target(
    monkeypatch, state, options, min_soc, floor, expect_floor, expect_target
):
    _use(
        monkeypatch,
        _Source(SourceReport("fake", SourceStatus.OK, NOW, timedelta(hours=6))),
    )
    real = rt.size_reserve_with_basis
    monkeypatch.setattr(
        rt,
        "size_reserve_with_basis",
        lambda *a, **k: (
            [floor] * len(k["step_starts"]),
            real(*a, **k)[1],
        ),
    )
    coord = _coord(options)
    runtime = rt.EmergencyReserveRuntime()
    # SoC 20 % of 10 kWh, level target 30 % (normal).
    await runtime.async_prepare(coord, options, NOW, _inputs(min_soc, soc_kwh=2.0))
    later = NOW + timedelta(minutes=15)
    await runtime.async_prepare(coord, options, later, _inputs(min_soc, soc_kwh=2.0))
    if state == "off":
        assert coord.emergency_reserve is None
        assert rt.emergency_reserve_diagnostics(None)["enabled"] is False
        assert "minutes_below" not in rt.emergency_reserve_diagnostics(None)
        return
    section = rt.emergency_reserve_diagnostics(coord.emergency_reserve, later)
    assert section["soc_below_level_target"] is expect_target
    assert section["soc_below_step_floor"] is expect_floor
    assert section["minutes_below_level_target"] == 15.0
    assert section["minutes_below"] == (15.0 if expect_floor else 0.0)


async def test_diagnostics_shortfall_keys_are_neutral_without_measurement(
    monkeypatch,
):
    _use(monkeypatch, _Source(_planned()))
    coord = _coord(ON)
    await rt.EmergencyReserveRuntime().async_prepare(coord, ON, NOW, _inputs())
    decision = rt.dataclasses.replace(coord.emergency_reserve, shortfall=None)
    section = rt.emergency_reserve_diagnostics(decision, NOW)
    assert section["soc_below_step_floor"] is None
    assert section["minutes_below"] is None
    assert section["last_at_or_above_step_floor"] is None


async def test_shortfall_minutes_restart_after_reserve_off_then_on(monkeypatch):
    _use(
        monkeypatch,
        _Source(SourceReport("fake", SourceStatus.OK, NOW, timedelta(hours=6))),
    )
    coord = _coord(ON)
    runtime = rt.EmergencyReserveRuntime()
    for minutes in (0, 15):
        at = NOW + timedelta(minutes=minutes)
        await runtime.async_prepare(coord, ON, at, _inputs(0.0, soc_kwh=2.0))
    on_section = rt.emergency_reserve_diagnostics(coord.emergency_reserve, at)
    assert on_section["minutes_below_level_target"] == 15.0
    # Off clears the decision and the tracker.
    at = NOW + timedelta(minutes=30)
    await runtime.async_prepare(coord, {}, at, _inputs(0.0, soc_kwh=2.0))
    assert coord.emergency_reserve is None
    # On again: the count restarts from 0, not from the earlier 15 minutes.
    at = NOW + timedelta(minutes=45)
    await runtime.async_prepare(coord, ON, at, _inputs(0.0, soc_kwh=2.0))
    again = rt.emergency_reserve_diagnostics(coord.emergency_reserve, at)
    assert again["minutes_below_level_target"] == 0.0
    assert again["soc_below_level_target"] is True


def _window_report(kind: str) -> SourceReport:
    start, end = NOW + timedelta(hours=3), NOW + timedelta(hours=7)
    if kind == "announced":
        return _planned()
    level = WarningLevel.YELLOW if kind == "elevated" else WarningLevel.ORANGE
    return SourceReport(
        source_id="fake",
        status=SourceStatus.OK,
        fetched_at=NOW,
        max_age=timedelta(hours=6),
        warnings=(WeatherWarning("wind", level, start, end, None),),
    )


@pytest.mark.parametrize("kind", ["elevated", "storm", "announced"])
@pytest.mark.parametrize("state", ["off", "on_not_raised", "on_raised"])
async def test_winter_target_holds_outside_a_risk_window(monkeypatch, kind, state):
    _use(monkeypatch, _Source(_window_report(kind)))
    options = {
        "off": {},
        "on_not_raised": {
            **ON,
            CONF_EMERGENCY_TARGET_NORMAL: 0.0,
            "emergency_target_winter": 0.0,
            "emergency_target_elevated": 0.0,
            "emergency_target_storm": 0.0,
            "emergency_target_announced": 0.0,
        },
        "on_raised": {**ON, "emergency_target_winter": 0.4},
    }[state]
    outs = {}
    for label, temp in (("cold", 2.0), ("mild", 10.0)):
        coord = _coord(options)
        coord.weather = _weather(temp)
        out = await rt.EmergencyReserveRuntime().async_prepare(
            coord, options, NOW, _inputs()
        )
        outs[label] = (out.problem.emergency_floor_frac, coord.emergency_reserve)
    cold, cold_decision = outs["cold"]
    mild, mild_decision = outs["mild"]
    if state == "off":
        assert cold is None and mild is None and cold_decision is None
        return
    assert cold_decision.risk.season_level is RiskLevel.WINTER
    assert mild_decision.risk.season_level is RiskLevel.NORMAL
    assert cold_decision.risk.level is mild_decision.risk.level
    if state == "on_not_raised":
        assert cold is None and mild is None
        return
    assert cold is not None and mild is not None
    # Before the window the winter target (never below normal) applies.
    assert cold[0] > mild[0]
    # Inside the window the assessed level applies, the higher floor wins.
    assert max(cold) >= max(mild)
    # After the window the season floor returns, not the normal target.
    assert cold[-1] > mild[-1]


@pytest.mark.parametrize(
    ("weather", "mean", "source", "basis", "level"),
    [
        (_weather(2.04), 2.0, "primary", "temperature", "winter"),
        (_weather(10.0, slot="secondary"), 10.0, "secondary", None, "normal"),
        (None, None, None, None, "normal"),
    ],
)
async def test_season_block_reports_mean_source_basis_and_levels(
    monkeypatch, weather, mean, source, basis, level
):
    decision, _ = await _decision(monkeypatch, ON, weather)
    season = rt.emergency_reserve_diagnostics(decision, NOW)["season"]
    assert season["mean_temp_c"] == mean
    assert season["weather_source"] == source
    assert season["basis"] == basis
    assert season["threshold_c"] == 5.0
    assert (season["window_start_month"], season["window_end_month"]) == (12, 2)
    assert [c["level"] for c in season["step_levels"]] == [level]
    assert rt.forecast_temperatures_with_source(weather, NOW)[1] == source


async def test_season_block_shows_the_switch_at_the_window_edge(monkeypatch):
    start = datetime(2026, 11, 30, 20, 0, tzinfo=NOW.tzinfo)
    monkeypatch.setattr(rt.dt_util, "as_local", lambda d: d)
    _use(monkeypatch)
    coord = _coord(ON)
    now = start
    await rt.EmergencyReserveRuntime().async_prepare(coord, ON, now, _inputs())
    season = rt.emergency_reserve_diagnostics(coord.emergency_reserve, now)["season"]
    levels = season["step_levels"]
    assert [c["level"] for c in levels][:2] == ["normal", "winter"]
    assert levels[1]["from"] >= "2026-12-01"
    assert season["weather_source"] is None and season["mean_temp_c"] is None


def _mild_then_cold(hours: int = 72) -> WeatherState:
    """Hourly points: mild for the first 24 h, cold afterwards."""
    points = tuple(
        WeatherPoint(
            time=NOW + timedelta(hours=h),
            temperature_c=12.0 if h < 24 else 0.0,
            temperature_low_c=None,
            humidity_pct=None,
            cloud_pct=None,
            precip_mm=None,
        )
        for h in range(hours)
    )
    fetch = WeatherFetch("weather.x", "hourly", NOW, points, None)
    return WeatherState(primary=fetch)


def test_forecast_temperature_points_keep_the_times_and_the_window():
    weather = _mild_then_cold()
    end = NOW + timedelta(hours=30)
    points = rt.forecast_temperature_points(weather, NOW, end)
    assert points[0] == (NOW, 12.0)
    assert points[-1] == (NOW + timedelta(hours=29), 0.0)
    assert len(points) == 30
    assert rt.forecast_temperature_points(None, NOW, end) == []
    assert rt.forecast_temperatures_c(weather, NOW) == [12.0] * 24


async def _season_floors(monkeypatch, *, raised: bool, weather=None):
    sources = (_Source(_planned()),) if raised else ()
    decision, _ = await _decision(
        monkeypatch, ON, weather or _mild_then_cold(), *sources
    )
    return decision.floor_frac_per_step


@pytest.mark.parametrize("state", ["off", "on_not_raised", "on_raised"])
async def test_season_follows_the_temperature_of_each_step(monkeypatch, state):
    options = {**ON, CONF_EMERGENCY_RESERVE_ENABLED: state != "off"}
    if state == "off":
        decision, out = await _decision(monkeypatch, options, _mild_then_cold())
        assert decision is None
        assert out.problem.emergency_floor_frac is None
        return
    base = await _season_floors(monkeypatch, raised=False)
    # Normal target at the start, winter target once the cold shifts in.
    assert base[0] == pytest.approx(0.3)
    assert base[-1] > base[0]
    if state == "on_not_raised":
        return
    raised = await _season_floors(monkeypatch, raised=True)
    # The planned interruption runs from 3 h to 7 h after NOW.
    starts = rt._step_starts(NOW, len(base))
    window = [
        i
        for i, st in enumerate(starts)
        if st + timedelta(minutes=15) > NOW + timedelta(hours=3)
        and st < NOW + timedelta(hours=7)
    ]
    assert window
    assert all(raised[i] >= base[i] for i in range(len(base)))
    assert any(raised[i] > base[i] for i in window)
    # Outside the window each step keeps its own season floor.
    outside = [i for i in range(len(base)) if i not in window]
    assert [raised[i] for i in outside] == [base[i] for i in outside]


async def test_a_held_winter_level_no_longer_lifts_the_floors_of_mild_steps(
    monkeypatch,
):
    """The per-step season replaces the held assessed level (no dwell effect)."""
    _use(monkeypatch)
    coord = _coord(ON)
    runtime = rt.EmergencyReserveRuntime()
    coord.weather = _weather(2.0)
    await runtime.async_prepare(coord, ON, NOW, _inputs())
    assert coord.emergency_reserve.risk.level is RiskLevel.WINTER
    later = NOW + timedelta(minutes=30)
    coord.weather = _weather(12.0, start=later)
    await runtime.async_prepare(coord, ON, later, _inputs())
    decision = coord.emergency_reserve
    assert decision.risk.level is RiskLevel.WINTER  # held by the dwell
    floors = decision.floor_frac_per_step
    assert floors == (pytest.approx(0.3),) * len(floors)


@pytest.mark.parametrize("raised", [False, True])
async def test_decision_publishes_the_season_of_the_current_step(monkeypatch, raised):
    sources = (_Source(_planned(NOW)),) if raised else ()
    _use(monkeypatch, *sources)
    for temp, level in ((2.0, RiskLevel.WINTER), (12.0, RiskLevel.NORMAL)):
        coord = _coord(ON)
        coord.weather = _weather(temp)
        await rt.EmergencyReserveRuntime().async_prepare(coord, ON, NOW, _inputs())
        assert coord.emergency_reserve.current_season is level


async def test_decision_has_no_season_while_the_reserve_is_off(monkeypatch):
    options = {**ON, CONF_EMERGENCY_RESERVE_ENABLED: False}
    decision, _ = await _decision(monkeypatch, options, _mild_then_cold())
    assert decision is None


# --- The configurable winter window (months, local date) ---


@pytest.mark.parametrize(
    ("options", "start", "end"),
    [
        ({}, 12, 2),
        ({"emergency_winter_start_month": 11, "emergency_winter_end_month": 3}, 11, 3),
        (
            {"emergency_winter_start_month": 11.0, "emergency_winter_end_month": 1},
            11,
            1,
        ),
        ({"emergency_winter_start_month": 0, "emergency_winter_end_month": 13}, 12, 2),
        (
            {"emergency_winter_start_month": "x", "emergency_winter_end_month": None},
            12,
            2,
        ),
        (
            {"emergency_winter_start_month": True, "emergency_winter_end_month": 2.5},
            12,
            2,
        ),
        ({"emergency_winter_start_month": -1}, 12, 2),
    ],
)
def test_risk_config_from_options(options, start, end):
    config = rt.risk_config_from_options(options)
    assert (config.winter_start_month, config.winter_end_month) == (start, end)


DEC_15 = datetime(2027, 12, 15, 10, 7, tzinfo=UTC)
_WINTER_OPTIONS = {
    **ON,
    "emergency_target_winter": 0.4,
    "emergency_target_elevated": 0.6,
    "emergency_target_storm": 0.8,
    "emergency_target_announced": 1.0,
}


def _window_floors(now, options, raised):
    """Run the runtime on a 9 C forecast; return (decision, prepared inputs)."""

    async def run(monkeypatch):
        _use(monkeypatch, *((_Source(_planned(now)),) if raised else ()))
        coord = _coord(options)
        coord.weather = _weather(9.0, start=now)
        out = await rt.EmergencyReserveRuntime().async_prepare(
            coord, options, now, _inputs(load_forecast=_fc(0.0))
        )
        return coord.emergency_reserve, out

    return run


def _real_floor_percent(decision, step):
    """The floor the writer uses (write floor), apart from the policy floor."""
    from custom_components.alpha_ems_manager.battery import BatteryReserve

    reserve = BatteryReserve(
        configured_min_soc_percent=10.0,
        effective_min_soc_percent=15.0,
        source="emergency",
        discharge_floor_percent=rt.effective_discharge_floor_percent(
            10.0, decision.floor_frac_per_step[step] * 100
        ),
    )
    assert reserve.write_floor_percent != reserve.effective_min_soc_percent
    return reserve.write_floor_percent, reserve.rounded_write_floor_percent


@pytest.mark.parametrize("state", ["off", "on_not_raised", "on_raised"])
async def test_a_mild_forecast_on_a_winter_date_uses_the_winter_target(
    monkeypatch, state
):
    options = {**_WINTER_OPTIONS, CONF_EMERGENCY_RESERVE_ENABLED: state != "off"}
    before = _inputs()
    decision, out = await _window_floors(DEC_15, options, state == "on_raised")(
        monkeypatch
    )
    if state == "off":
        assert decision is None
        assert out.problem.emergency_floor_frac is None
        assert out.problem.battery == before.problem.battery
        return
    floors = decision.floor_frac_per_step
    assert decision.risk.season_level is RiskLevel.WINTER
    if state == "on_not_raised":
        assert floors == (pytest.approx(0.4),) * len(floors)
        write, rounded = _real_floor_percent(decision, 0)
        assert write == pytest.approx(40.0)
        assert rounded == 41
        return
    assert min(floors) == pytest.approx(0.4)
    assert max(floors) == pytest.approx(1.0)  # the higher floor wins
    write, rounded = _real_floor_percent(decision, floors.index(max(floors)))
    assert (write, rounded) == (pytest.approx(100.0), 100)


@pytest.mark.parametrize("state", ["on_not_raised", "on_raised"])
async def test_a_mild_forecast_outside_the_window_gives_the_normal_level(
    monkeypatch, state
):
    options = {
        **_WINTER_OPTIONS,
        "emergency_winter_start_month": 11,
        "emergency_winter_end_month": 11,
    }
    decision, _ = await _window_floors(DEC_15, options, state == "on_raised")(
        monkeypatch
    )
    assert decision.risk.season_level is RiskLevel.NORMAL
    floors = decision.floor_frac_per_step
    assert min(floors) == pytest.approx(0.3)
    assert max(floors) == pytest.approx(0.3 if state == "on_not_raised" else 1.0)


async def test_the_window_uses_local_time_not_utc(monkeypatch):
    from zoneinfo import ZoneInfo

    from homeassistant.util import dt as dt_util

    late = datetime(2027, 11, 30, 23, 30, tzinfo=UTC)  # 1 December locally
    try:
        dt_util.set_default_time_zone(ZoneInfo("Europe/Amsterdam"))
        decision, _ = await _window_floors(late, _WINTER_OPTIONS, False)(monkeypatch)
        assert decision.risk.season_level is RiskLevel.WINTER
        assert decision.floor_frac_per_step[0] == pytest.approx(0.4)
        dt_util.set_default_time_zone(UTC)
        decision, _ = await _window_floors(late, _WINTER_OPTIONS, False)(monkeypatch)
        assert decision.risk.season_level is RiskLevel.NORMAL
    finally:
        dt_util.set_default_time_zone(UTC)


# --- floor guarantees through the production path (issue #2619) --------------

_QUIET = SourceReport(
    source_id="fake",
    status=SourceStatus.OK,
    fetched_at=NOW,
    max_age=timedelta(hours=6),
)
_FLOOR_CASES = {
    "off": ({}, None),
    "on_not_raised": (ON, _QUIET),
    "on_raised": (ON, _planned(NOW - timedelta(hours=3))),
}
_DEVICE_CUTOFF = 10.0  # the inverter's own cutoff as read; never written here


class _SpyServices:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def async_call(self, *args, **kwargs):
        self.calls.append((args, kwargs))


async def _write_floor(monkeypatch, case, configured=0.0):
    """Run the runtime, the coordinator's floor resolution and the plan build.

    Mirrors ``_build_battery_plan`` with the real functions: the decision the
    runtime stored, ``physical_floor_percent``, ``effective_discharge_floor_percent``
    and ``build_plan``. Returns the plan reserve and the inverter write spies.
    """
    from custom_components.alpha_ems_manager import alphaess_device
    from custom_components.alpha_ems_manager.plan import build_plan

    options, report = _FLOOR_CASES[case]
    _use(monkeypatch, *([] if report is None else [_Source(report)]))
    writes: list = []
    monkeypatch.setattr(
        alphaess_device,
        "plan_dispatch_cutoff",
        lambda *a, **k: writes.append(("plan_dispatch_cutoff", a, k)),
    )
    services = _SpyServices()
    coord = _coord(options)
    coord.hass = SimpleNamespace(
        async_add_executor_job=coord.hass.async_add_executor_job, services=services
    )
    await rt.EmergencyReserveRuntime().async_prepare(
        coord, options, NOW, _inputs(min_soc=configured)
    )
    decision = coord.emergency_reserve
    reserve_now = (
        decision.current_reserve_frac * 100.0
        if decision is not None and decision.enabled
        else None
    )
    physical = rt.physical_floor_percent(configured, options, _DEVICE_CUTOFF)
    resolved = rt.effective_discharge_floor_percent(physical, reserve_now)
    plan = build_plan(
        soc_percent=50.0,
        capacity_kwh=10.0,
        max_charge_kw=5.0,
        max_discharge_kw=5.0,
        round_trip_efficiency_percent=90.0,
        configured_min_soc_percent=resolved,
        today_forecast=None,
        tomorrow_forecast=None,
        elapsed_intervals=0,
        today=NOW.date(),
        discharge_floor_percent=resolved,
        reserve_binds=resolved > physical,
    )
    return plan.reserve, physical, reserve_now, writes, services.calls


@pytest.mark.parametrize("configured", [0.0, 2.0])
async def test_write_floor_per_reserve_state_through_the_production_path(
    monkeypatch, configured
):
    from custom_components.alpha_ems_manager.ems.reserve_model.rounding import (
        rounded_cutoff_percent,
    )

    results = {}
    for case in _FLOOR_CASES:
        results[case] = await _write_floor(monkeypatch, case, configured)
    off, not_raised, raised = (results[c][0] for c in _FLOOR_CASES)

    # Off: the policy floor alone (device cutoff binds), no reserve decision.
    assert results["off"][2] is None
    assert off.write_floor_percent == max(configured, _DEVICE_CUTOFF)
    # On, not raised: the reserve target (normal 30 %) beats the physical floor.
    assert not_raised.write_floor_percent == pytest.approx(
        max(results["on_not_raised"][1], results["on_not_raised"][2])
    )
    assert not_raised.write_floor_percent > off.write_floor_percent
    # On, raised: the higher floor wins.
    assert raised.write_floor_percent > not_raised.write_floor_percent
    assert raised.write_floor_percent == pytest.approx(results["on_raised"][2])
    for reserve, physical, *_ in results.values():
        # Policy floor (physical) and real write floor differ when on; never 0.
        assert reserve.write_floor_percent > 0.0
        assert reserve.write_floor_percent >= physical
        assert reserve.rounded_write_floor_percent == rounded_cutoff_percent(
            reserve.write_floor_percent
        )
    assert not_raised.write_floor_percent != results["on_not_raised"][1]
    assert raised.write_floor_percent != results["on_raised"][1]
    assert not_raised.source == RESERVE_EMERGENCY
    assert off.source == RESERVE_CONFIGURED


@pytest.mark.parametrize("case", sorted(_FLOOR_CASES))
async def test_reserve_path_never_writes_or_lowers_the_inverter_cutoff(
    monkeypatch, case
):
    reserve, _physical, _now, writes, service_calls = await _write_floor(
        monkeypatch, case
    )
    assert writes == []
    assert service_calls == []
    # The floor handed to control is never below the cutoff the inverter holds.
    assert reserve.write_floor_percent >= _DEVICE_CUTOFF
    assert reserve.rounded_write_floor_percent >= _DEVICE_CUTOFF
