"""The ``ems_shadow`` diagnostics section: synthetic timings, closed enums only."""

from __future__ import annotations

import dataclasses
import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.forecast.load_metric import (
    since_install_start,
)
from custom_components.alpha_ems_manager.ems.forecast.weather_fallback import (
    WeatherStatus,
)
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome
from custom_components.alpha_ems_manager.ems_runner import LiveSelector, ShadowRunner

ENTITY_ID = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")
CLOSED = {
    "ok",
    "timeout",
    "error",
    "infeasible",
    "no_solver",
    "idle",
    "quarter",
    "price_set",
    "soc_deviation",
    "forecast",
    "season",
    "initial",
    "no_prices",
    "no_soc",
    "no_forecast",
    "invalid_config",
    "no_dp_plan",
    "misaligned",
    "shadow-estimate",
    "measured",
    "primary",
    "secondary",
    "stored",
    "seasonal",
    "current",
    "learned",
    "default",
    "per_quarter",
}


def _ran_runner(n: int = 100) -> ShadowRunner:
    runner = ShadowRunner()
    for i in range(n):
        runner.timings.record(10.0 + i, "ok")
    runner.last_outcome = PlannerOutcome(None, "ok", 109.0, "quarter")
    runner.last_trigger = "quarter"
    runner.last_reason = "ok"
    return runner


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def test_section_absent_before_first_run() -> None:
    assert ShadowRunner().diagnostics() is None


def test_last_failure_is_null_after_successful_rounds() -> None:
    assert _ran_runner(2).diagnostics()["last_failure"] is None


def test_last_failure_holds_only_closed_strings_and_the_timestamp() -> None:
    runner = _ran_runner(2)
    runner.last_failure = {
        "at": "2027-01-05T10:07:00+01:00",
        "status": "timeout",
        "reason": "quarter",
        "input_reason": "ok",
    }
    block = runner.diagnostics()["last_failure"]
    assert set(block) == {"at", "status", "reason", "input_reason"}
    assert {v for k, v in block.items() if k != "at"} <= CLOSED | {
        "skipped",
        "timeout",
        "infeasible",
        "error",
        "no_solver",
        "no_inputs",
    }
    datetime.fromisoformat(block["at"])


def test_p95_and_status_after_a_run() -> None:
    report = _ran_runner(3).diagnostics()
    assert report["timings"]["p95_ms"] == 12.0
    assert report["last_status"] == "ok"
    assert report["last_trigger"] == "quarter"


def test_last_replan_is_null_before_any_replan_and_serialises() -> None:
    import json

    block = _ran_runner(1).diagnostics()["last_replan"]
    assert block == {
        "trigger": None,
        "reason": None,
        "at": None,
        "price_event_to_replan_seconds": None,
    }
    json.dumps(block)


def test_price_event_then_price_set_replan_records_latency() -> None:
    import json
    from datetime import UTC, datetime, timedelta

    runner = _ran_runner(1)
    t0 = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
    runner.note_price_event(t0)
    runner._record_replan(
        PlannerOutcome(None, "ok", 5.0, "price_set"), t0 + timedelta(seconds=42)
    )
    block = runner.diagnostics()["last_replan"]
    assert block["trigger"] == "price_set"
    assert block["reason"] == "price_set"
    assert block["price_event_to_replan_seconds"] == 42.0
    assert block["at"] == (t0 + timedelta(seconds=42)).isoformat()
    json.dumps(block)
    # The event is consumed: a later quarter replan carries no latency.
    runner._record_replan(
        PlannerOutcome(None, "ok", 5.0, "quarter"), t0 + timedelta(minutes=15)
    )
    assert runner.diagnostics()["last_replan"]["price_event_to_replan_seconds"] is None


def test_price_event_through_the_coordinator_and_a_real_cycle(monkeypatch) -> None:
    """``_on_price_source_change`` feeds the runner; ``async_run`` records it."""
    import asyncio
    import json
    from datetime import timedelta
    from unittest.mock import AsyncMock

    from homeassistant.util import dt as dt_util

    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
    from custom_components.alpha_ems_manager.ems.planner import loop as loop_mod

    from .test_ems_shadow_runner import NOW, _coordinator, _view

    coord = _coordinator()
    coord._price_refresh_debouncer = SimpleNamespace(async_call=AsyncMock())
    asyncio.run(coord.ems_shadow.async_run(coord, NOW, _view()))
    first = coord.ems_shadow.diagnostics()["last_replan"]
    assert first["trigger"] == "initial"
    assert first["price_event_to_replan_seconds"] is None

    monkeypatch.setattr(dt_util, "utcnow", lambda: NOW + timedelta(seconds=90))
    asyncio.run(AlphaEmsCoordinator._on_price_source_change(coord))
    coord._price_refresh_debouncer.async_call.assert_awaited_once()

    monkeypatch.setattr(loop_mod, "_detect_events", lambda last, inputs: ["price_set"])
    asyncio.run(
        coord.ems_shadow.async_run(coord, NOW + timedelta(seconds=150), _view())
    )
    block = coord.ems_shadow.diagnostics()["last_replan"]
    assert block["trigger"] == "price_set"
    assert block["price_event_to_replan_seconds"] == 60.0
    assert block["at"] == (NOW + timedelta(seconds=150)).isoformat()
    json.dumps(block)


def test_the_dp_versus_lp_comparison_is_no_longer_published() -> None:
    report = _ran_runner(100).diagnostics()
    assert "comparisons" not in report
    assert "last_comparison_skip" not in report


def test_plan_execution_block_has_eight_keys_and_hold_divergence() -> None:
    block = _ran_runner(1).diagnostics()["plan_execution"]
    assert set(block) == {
        "quarters",
        "mean_basis",
        "mean_abs_deviation_kwh",
        "mean_signed_bias_kwh",
        "unmeasured_quarters",
        "mean_abs_power_error_kw",
        "mean_grid_kw",
        "median_first_response_s",
        "executed_basis",
        "hold_divergence",
        "hold_leak",
        "hold_discharge_commanded",
        "daily_not_executed",
    }
    block.pop("daily_not_executed")
    assert block.pop("executed_basis") in ("dc", None)
    assert block.pop("hold_leak") == {
        "days": {},
        "kwh_threshold": 0.1,
        "reserve_margin_pct": 1.0,
    }
    assert block.pop("hold_discharge_commanded") == {
        "days": {},
        "kwh_threshold": 0.1,
        "reserve_margin_pct": 1.0,
    }
    assert block.pop("mean_basis") == "per_quarter"
    hold = block.pop("hold_divergence")
    assert all(v is None or isinstance(v, (int, float)) for v in block.values())
    assert set(hold) == {
        "days",
        "battery_threshold_kwh",
        "import_threshold_kwh",
        "battery_power_threshold_kw",
    }
    assert hold["days"] == {}
    assert isinstance(hold["battery_threshold_kwh"], float)
    assert isinstance(hold["import_threshold_kwh"], float)


def test_own_mode_far_row_guard_block_keys_and_values() -> None:
    runner = _ran_runner(1)
    assert runner.diagnostics()["own_mode_far_row_guard"] == {
        "engaged": False,
        "reason": None,
        "nearest_blocked_offset_quarters": None,
        "status": "idle",
    }
    runner.non_steerable_source = SimpleNamespace(
        last_own_mode_guard={
            "engaged": True,
            "reason": "modelled_prices_only",
            "nearest_blocked_offset_quarters": 3,
            "status": "violated",
        }
    )
    block = runner.diagnostics()["own_mode_far_row_guard"]
    assert set(block) == {
        "engaged",
        "reason",
        "nearest_blocked_offset_quarters",
        "status",
    }
    assert block["status"] == "violated"


def test_strings_are_closed_enums_never_entity_ids() -> None:
    report = _ran_runner(5).diagnostics()
    for r in (report,):
        for s in _strings(r):
            assert s in CLOSED
            assert not ENTITY_ID.match(s)


async def test_diagnostics_include_the_section_only_after_a_run(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator.ems_shadow = ShadowRunner()  # no round yet, not even a skipped one
    before = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert "ems_shadow" not in before
    coordinator.ems_shadow = _ran_runner(2)
    after = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert after["ems_shadow"]["timings"]["p95_ms"] == 11.0
    assert set(after) == set(before) | {"ems_shadow"}


WEATHER_KEYS = {"step", "source", "age_h", "points", "partial", "sigma", "cop_status"}


async def test_diagnostics_weather_section(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator.weather.status = None
    before = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert "ems_weather" not in before
    coordinator.weather.status = WeatherStatus(3, "stored", 2.5, 96, False)
    after = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert after["ems_weather"] == {
        "step": 3,
        "source": "stored",
        "age_h": 2.5,
        "points": 96,
        "partial": False,
        "sigma": "default",
        "cop_status": "default",
    }
    assert set(after) == set(before) | {"ems_weather"}


async def test_diagnostics_ev_sessions_section(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.ems.ev.sessions import ChargeSession

    coordinator = setup_integration.runtime_data
    coordinator.ev_sessions = []
    before = await async_get_config_entry_diagnostics(hass, setup_integration)
    empty = {
        "total": 0,
        "window_known": 0,
        "window_unknown": 0,
        "newest": [],
        "start_plan": {"entries": None, "total_kwh": None},
    }
    assert before["ev_sessions"] == empty
    del coordinator.ev_sessions  # a coordinator without the attribute
    missing = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert missing["ev_sessions"] == empty

    t0 = datetime(2030, 1, 1, 18, 0)
    known = ChargeSession(
        start=t0,
        weekday=1,
        start_hour=18,
        kwh=7.5,
        peak_kw=3.7,
        season="winter",
        plug_in=datetime(2030, 1, 1, 17, 30),
        unplug=datetime(2030, 1, 2, 7, 30),
        available_min=840.0,
        charging_min=120.0,
    )
    unknown = ChargeSession(
        start=datetime(2030, 1, 3, 18, 0),
        weekday=3,
        start_hour=18,
        kwh=4.0,
        peak_kw=3.7,
        season="winter",
    )
    coordinator.ev_sessions = [known, unknown]
    after = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = after["ev_sessions"]
    assert set(after) == set(before)
    assert block["total"] == 2
    assert block["window_known"] == 1
    assert block["window_unknown"] == 1
    newest_first = block["newest"]
    assert [row["window_known"] for row in newest_first] == [False, True]
    assert newest_first[0]["plug_in"] is None
    assert newest_first[0]["unplug"] is None
    assert newest_first[0]["available_min"] is None
    assert newest_first[0]["charging_min"] is None
    assert newest_first[0]["kwh"] == 4.0
    assert newest_first[1]["available_min"] == 840.0
    assert newest_first[1]["charging_min"] == 120.0

    coordinator.ev_sessions = [
        dataclasses.replace(known, start=datetime(2030, 2, day, 18, 0))
        for day in range(1, 10)
    ]
    capped = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "ev_sessions"
    ]
    assert capped["total"] == 9
    assert len(capped["newest"]) == 5
    assert capped["newest"][0]["start"].startswith("2030-02-09")


def test_ev_sessions_fields_are_documented() -> None:
    root = Path(__file__).resolve().parent.parent / "docs"
    fields = ("ev_sessions", "window_known", "window_unknown", "available_min")
    for page in ("en/diagnostics.md", "nl/diagnostics.md"):
        text = (root / page).read_text(encoding="utf-8")
        for name in (*fields, "charging_min", "plug_in", "unplug", "`null`"):
            assert name in text, (page, name)
    inventory = (root / "LEARNED_DATA_INVENTORY.md").read_text(encoding="utf-8")
    for name in (*fields, "charging_min", "never 0"):
        assert name in inventory, name


def _gate_record(day: date, chal: float = 0.9) -> dict[str, Any]:
    return {
        "day": day.isoformat(),
        "champion_mae_kwh": 1.0,
        "challenger_mae_kwh": chal,
        "champion_bias_pct": 2.0,
        "challenger_bias_pct": 2.0,
        "n": 10,
    }


def _set_gate(coordinator: Any, gate: dict[str, Any]) -> None:
    coordinator.ems_learned = dataclasses.replace(
        coordinator.ems_learned,
        extra={**coordinator.ems_learned.extra, "challenger": gate},
    )


async def test_diagnostics_load_gate_section(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    before = await async_get_config_entry_diagnostics(hass, setup_integration)
    fresh = before["ems_load_gate"]
    assert fresh["promotion"]["reason"] == "collecting_days"
    assert fresh["promotion"]["days"] == 0
    assert fresh["streak"] == 0
    assert fresh["last_day"] is None
    assert fresh["switched"] is False
    assert fresh["active_source"] == getattr(
        coordinator.ems_shadow, "load_source", None
    )
    gate = {"streak": 4, "last_day": "2026-03-02", "switched": False}
    _set_gate(coordinator, gate)
    coordinator.ems_shadow.load_source = "temperature"
    after = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = after["ems_load_gate"]
    assert {k: block[k] for k in gate} == gate
    assert block["active_source"] == "temperature"
    assert set(block["promotion"]) >= {
        "reason",
        "criterion_met",
        "days",
        "thresholds",
        "champion_mae",
        "challenger_mae",
        "champion_bias",
        "challenger_bias",
    }
    assert set(after) == set(before)
    json.dumps(after["ems_load_gate"])


@pytest.mark.parametrize(
    ("chal", "reason", "met"),
    [(0.9, "met", True), (0.99, "mae_gain_too_small", False)],
)
async def test_diagnostics_load_gate_promotion_records(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    chal: float,
    reason: str,
    met: bool,
) -> None:
    coordinator = setup_integration.runtime_data
    today = dt_util.now().date()
    recent = [_gate_record(today - timedelta(days=i), chal) for i in range(14)]
    _set_gate(
        coordinator,
        {
            "streak": 14,
            "last_day": today.isoformat(),
            "switched": False,
            "recent": recent,
        },
    )
    out = await async_get_config_entry_diagnostics(hass, setup_integration)
    promo = out["ems_load_gate"]["promotion"]
    assert promo["reason"] == reason
    assert promo["criterion_met"] is met
    assert promo["days"] == 14
    assert promo["champion_mae"] == pytest.approx(1.0)
    assert promo["challenger_mae"] == pytest.approx(chal)
    json.dumps(out["ems_load_gate"])


async def test_diagnostics_load_gate_promotion_failure_is_contained(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(*_args: Any, **_kw: Any) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.diagnostics.promotion_status", boom
    )
    out = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert out["ems_load_gate"]["promotion"] == {"reason": "unavailable"}
    assert out["ems_load_gate"]["streak"] == 0


async def test_cop_status_in_diagnostics(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator.weather.status = WeatherStatus(3, "stored", 2.5, 96, False)
    saved = coordinator.ems_learned
    try:
        for status in ("default", "partial", "learned"):
            coordinator.ems_learned = dataclasses.replace(
                saved, thermal={"cop": {"status": status}}
            )
            block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
                "ems_weather"
            ]
            assert block["cop_status"] == status
        for odd in (None, object(), "junk"):
            coordinator.ems_learned = odd
            block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
                "ems_weather"
            ]
            assert block["cop_status"] == "default"
        del coordinator.ems_learned
        block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
            "ems_weather"
        ]
        assert block["cop_status"] == "default"
    finally:
        coordinator.ems_learned = saved


async def test_weather_block_has_no_entity_id(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    for source in ("primary", "secondary", "stored", "seasonal", "current"):
        coordinator.weather.status = WeatherStatus(4, source, None, 10, True)
        block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
            "ems_weather"
        ]
        assert set(block) == WEATHER_KEYS
        for s in _strings(block):
            assert s in CLOSED
            assert not ENTITY_ID.match(s)


def test_non_steerable_block_holds_only_numbers_and_counts() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.ems.execution.steerability import (
        NonSteerableStats,
    )

    runner = _ran_runner(1)
    assert runner.diagnostics()["non_steerable"] is None
    runner.non_steerable_source = SimpleNamespace(
        non_steerable=NonSteerableStats(4, 1, {"soc_window": 1}, {"lp_no_charge": 2})
    )
    block = runner.diagnostics()["non_steerable"]
    assert set(block) == {
        "total_quarters",
        "steerable_quarters",
        "non_steerable_quarters",
        "non_steerable_share",
        "violations_by_code",
        "not_executable_by_reason",
        "hold_reason_by_reason",
    }
    assert block["non_steerable_share"] == 0.75
    assert not any(ENTITY_ID.match(k) for k in block["not_executable_by_reason"])


async def test_weather_sigma_reports_the_real_source(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator.weather.status = WeatherStatus(3, "stored", 2.5, 96, False)
    saved = coordinator.ems_learned
    try:
        coordinator.ems_learned = dataclasses.replace(
            saved,
            weather={"error_table": {"0": {"n": 100, "bias_k": 0.2, "sigma_k": 1.4}}},
        )
        block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
            "ems_weather"
        ]
        assert block["sigma"] == "learned"
        coordinator.ems_learned = dataclasses.replace(saved, weather={})
        block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
            "ems_weather"
        ]
        assert block["sigma"] == "default"
    finally:
        coordinator.ems_learned = saved


async def test_decision_records_key_is_present_in_both_compat_modes(
    hass: HomeAssistant, setup_integration: MockConfigEntry, monkeypatch
) -> None:
    from custom_components.alpha_ems_manager import const

    coordinator = setup_integration.runtime_data
    coordinator.store.decisions[:] = [{"cost_eur": 1.0}]
    monkeypatch.setattr(const, "STORAGE_LAYOUT_COMPAT", False)
    off = await async_get_config_entry_diagnostics(hass, setup_integration)
    monkeypatch.setattr(const, "STORAGE_LAYOUT_COMPAT", True)
    on = await async_get_config_entry_diagnostics(hass, setup_integration)

    def block(payload):
        def walk(value):
            if isinstance(value, dict):
                if "decision_records" in value:
                    return value["decision_records"]
                for v in value.values():
                    found = walk(v)
                    if found is not None:
                        return found
            return None

        return walk(payload)

    assert block(off)["records"] == [] and block(off)["retained"] == 0
    assert block(on)["records"] == [{"cost_eur": 1.0}]


async def test_battery_efficiency_block(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The block carries the four numeric-or-None keys plus ``resolved``, no ledger."""
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["battery_efficiency"]
    assert set(block) == {
        "configured_pct",
        "learned_pct",
        "effective_pct",
        "gap_pct",
        "learned_raw",
        "learned_rejected",
        "rejected_reason",
        "resolved",
        "days_used",
        "days_skipped",
        "mixed_meter_devices",
        "source_match",
        "legacy_days_used",
        "windows_valid",
        "windows_skipped",
        "window_reject_reasons",
        "counter_side",
        "inverter_profile",
    }
    assert set(block["inverter_profile"]) == {
        "key",
        "eta_i",
        "measuring_side",
        "source",
        "confidence",
        "round_trip_visible",
        "round_trip",
        "inverter_source",
    }
    assert block["inverter_profile"]["source"] in {
        "registry",
        "voltage_class",
        "default",
    }
    assert block["counter_side"] == {
        "label": "not computed",
        "reason": "no_counter",
        "side": None,
        "charge_counter_configured": False,
        "discharge_counter_configured": False,
    }
    assert block["resolved"] == {
        "value": block["configured_pct"],
        "source": "default",
        "confidence": None,
        "last_trusted_age_days": None,
        "not_used_reason": "no_learned_value",
    }
    assert block["learned_pct"] is None
    assert block["learned_raw"] is None
    assert block["learned_rejected"] is None
    assert block["rejected_reason"] is None
    assert block["gap_pct"] is None
    assert block["effective_pct"] == block["configured_pct"]
    assert block["days_used"] is None
    assert block["mixed_meter_devices"] is None


async def test_diagnostics_forecast_error_trend_has_no_raw_series(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    from custom_components.alpha_ems_manager.ems.forecast.score import ForecastScore

    coordinator = setup_integration.runtime_data
    empty = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert empty["ems_forecast_error_trend"]["quantities"] == {}
    today = dt_util.now().date()
    for i in range(3):
        coordinator.forecast_error_trend.record(
            "pv",
            "pv_correction",
            today - timedelta(days=i),
            ForecastScore(2.0, 1.0, 0.1, 0.1, 0.1, 0.8, 8),
        )
    coordinator.forecast_error_trend.set_active("pv", "pv_correction")
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "ems_forecast_error_trend"
    ]
    assert block["active"] == {"pv": "pv_correction"}
    entry = block["quantities"]["pv"]["pv_correction"]
    assert entry["7d"] == {
        "mae_kwh": 2.0,
        "samples": 24,
        "days": 3,
        "span_days": 3,
    }
    assert entry["weeks"] >= 1
    assert "days" not in entry and "weekly" not in entry


async def test_diagnostics_load_forecast_metric_is_wired_and_read_only(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
        LOAD_CHAMPION_MATURE_ID,
    )
    from custom_components.alpha_ems_manager.ems.forecast.score import ForecastScore
    from custom_components.alpha_ems_manager.history_store import DayIndexRow

    coordinator = setup_integration.runtime_data
    today = dt_util.now().date()
    for offset, (n, bias) in {
        1: (96, 10.0),
        2: (48, 4.0),
        3: (96, -2.0),
        0: (96, 50.0),
    }.items():
        coordinator.forecast_error_trend.record(
            "load",
            LOAD_CHAMPION_MATURE_ID,
            today - timedelta(days=offset),
            ForecastScore(1.0, bias, 0, 0, 0, 0, n),
        )
    for offset, (pred, act, err) in {
        1: (11, 10, 2),
        2: (9, 10, 1.5),
        3: (21, 20, 3),
    }.items():
        coordinator.history.days[today - timedelta(days=offset)] = DayIndexRow(
            summary={"c": 96, "ps": pred, "as": act, "ae": err}
        )
    trend_before = coordinator.forecast_error_trend.to_dict()
    runner_before = coordinator.data
    started = since_install_start(dt_util.get_default_time_zone())
    assert started.isoformat() == "2027-01-01T23:00:00+00:00"
    coordinator._ems_since_install = {
        started + timedelta(minutes=15 * i): (0.3, 0.2) for i in range(30)
    }

    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "load_forecast_metric"
    ]
    since = block["since_install"]
    assert since["quarters"] == 30
    assert (since["bias_pct"], since["mae_kwh"], since["status"]) == (50.0, 0.1, "ok")
    assert since["started_at"] == started.isoformat()
    manifest = (
        Path(__file__).parents[1]
        / "custom_components"
        / "alpha_ems_manager"
        / "manifest.json"
    )
    assert since["installed_version"] == json.loads(manifest.read_text())["version"]
    w = block["windows"]["7"]
    assert (w["bias_pct"], w["wape_pct"], w["status"]) == (2.5, 16.25, "known")
    assert w["base_load_bias_pct"] == 4.0
    assert block["definition"] == "house_load_without_ev_pooled"
    assert block["cross_check"]["b_bias_pct"] == 2.5
    assert block["cross_check"]["delta_pp"] == 1.5
    gap = block["gap_breakdown"]
    assert gap["retention"] == "in_memory_capped"
    assert set(gap) >= {"per_quarter", "per_day", "counters", "delta_pct_points"}
    assert gap["counters"]["buckets"] == 216
    shadow = block["shadow_base_native"]
    assert set(shadow) == {"days", "bias_pct", "mae_kwh_per_day", "champion"}
    assert coordinator.forecast_error_trend.to_dict() == trend_before
    assert coordinator.data is runner_before


async def test_diagnostics_since_install_restores_from_the_runtime_store(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.ems_runtime.learned import (
        SINCE_INSTALL_KEY,
    )

    coordinator = setup_integration.runtime_data
    start = since_install_start(dt_util.get_default_time_zone())
    for n, status in ((24, "ok"), (23, "insufficient")):
        rows = [
            [(start + timedelta(minutes=15 * i)).isoformat(), 0.3, 0.2]
            for i in range(n)
        ]
        # a simulated restart: fresh ring and flag, same runtime store
        coordinator.runtime_store.set_section(SINCE_INSTALL_KEY, {"v": 1, "rows": rows})
        coordinator._ems_since_install = {}
        coordinator._ems_since_install_restored = False
        block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
            "load_forecast_metric"
        ]["since_install"]
        assert (block["quarters"], block["status"]) == (n, status)
        assert block["started_at"] == start.isoformat()


async def test_diagnostics_load_bias_is_one_definition_in_both_blocks(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
        LOAD_CHAMPION_MATURE_ID,
    )
    from custom_components.alpha_ems_manager.ems.forecast.score import ForecastScore
    from custom_components.alpha_ems_manager.history_store import DayIndexRow

    coordinator = setup_integration.runtime_data
    today = dt_util.now().date()
    for offset in (1, 2, 3):
        coordinator.forecast_error_trend.record(
            "load",
            LOAD_CHAMPION_MATURE_ID,
            today - timedelta(days=offset),
            ForecastScore(1.0, 4.0, 0, 0, 0, 0, 96),
        )
    for offset, (pred, act, err) in {
        1: (11, 10, 2),
        2: (9, 10, 1.5),
        3: (21, 20, 3),
    }.items():
        coordinator.history.days[today - timedelta(days=offset)] = DayIndexRow(
            summary={"c": 96, "ps": pred, "as": act, "ae": err}
        )

    report = await async_get_config_entry_diagnostics(hass, setup_integration)
    metric = report["load_forecast_metric"]
    metric_window = metric["windows"]["7"]
    perf = report["performance_windows"]["7"]["kpis"]["load_bias_pct"]
    assert metric_window["status"] == "known" and perf["status"] == "known"
    assert metric_window["bias_pct"] == 2.5
    assert perf["value"] == metric_window["bias_pct"]
    assert perf["definition"] == metric["definition"] == "house_load_without_ev_pooled"


async def test_diagnostics_double_count_check_uses_recorded_alignment_rows(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.ems.forecast.load_metric import (
        double_count_verdict,
    )
    from custom_components.alpha_ems_manager.ems_runtime import learned
    from tests.test_ems_load_alignment import _three_closed_days

    # The helper runs its own event loop, so it goes through the executor.
    recorded = await hass.async_add_executor_job(_three_closed_days)
    rows = learned.load_alignment_rows(recorded)
    coordinator = setup_integration.runtime_data
    coordinator.load_alignment = recorded.load_alignment

    report = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = report["load_double_count_check"]
    assert block == double_count_verdict(
        rows,
        rejections=learned.load_alignment_rejections(recorded),
        airco_block=report["learned_base_airco_shadow"],
    )
    assert "learned_base_airco_shadow" in report
    assert block["airco_in_base"]["verdict"] == "unknown"
    assert block["days_needed"] == 3 and block["provisional_verdict"] is None
    assert block["days_valid"] == 3
    assert block["verdict"] in {"consistent", "suspect"}
    assert report["load_forecast_alignment"] == [
        {k: v for k, v in r.items() if k != "base_quarters"} for r in rows
    ]


async def test_diagnostics_alignment_rows_drop_base_quarters(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.ems.forecast.load_metric import (
        double_count_verdict,
    )
    from custom_components.alpha_ems_manager.ems_runtime import learned
    from tests.test_ems_load_alignment import _three_closed_days

    recorded = await hass.async_add_executor_job(_three_closed_days)
    rows = learned.load_alignment_rows(recorded)
    assert all("base_quarters" in r for r in rows)
    plain = [{k: v for k, v in r.items() if k != "base_quarters"} for r in rows]
    # A legacy row without the key is reported unchanged.
    legacy = [*rows[:2], dict(plain[2])]
    coordinator = setup_integration.runtime_data
    coordinator.load_alignment = recorded.load_alignment
    report = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert report["load_forecast_alignment"] == plain
    assert all("base_quarters" not in r for r in report["load_forecast_alignment"])
    assert report["load_double_count_check"] == double_count_verdict(
        plain,
        rejections=learned.load_alignment_rejections(recorded),
        airco_block=report["learned_base_airco_shadow"],
    )
    assert double_count_verdict(rows) == double_count_verdict(plain)
    assert double_count_verdict(legacy) == double_count_verdict(plain)


OUTAGE_KEYS = {
    "cycles",
    "modes_visited",
    "mode_cycles",
    "mode_seconds",
    "safety_hits",
    "safety_hit_total",
    "grid",
    "source_unknown",
    # Added by #2896: the phase-voltage discovery result.
    "discovery",
    # Added by #2947: effective work-mode entity, scope, value, code 2.
    "work_mode",
    # Added by #2961: voltage listener state (counts and timestamps only).
    "listener",
}


async def test_outage_block_has_only_the_documented_keys_and_no_ids(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.ems.outage.plan import (
        Plan,
        PlannedAction,
    )
    from custom_components.alpha_ems_manager.ems.outage.report import ShadowSummary

    coordinator = setup_integration.runtime_data
    empty = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert set(empty["outage"]) == OUTAGE_KEYS
    assert empty["outage"]["cycles"] == 0
    # No outage source on a synthetic install: the source is unknown, never "ok".
    assert empty["outage"]["source_unknown"] is True

    summary = ShadowSummary()
    plan = Plan(
        "saving",
        (PlannedAction("switch.secret_boiler", "on", "safety: frost risk, x"),),
    )
    summary.observe(SimpleNamespace(mode="saving", plan=plan))
    coordinator.outage_shadow = SimpleNamespace(summary=summary)
    after = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert set(after["outage"]) == OUTAGE_KEYS
    assert after["outage"]["safety_hits"] == {"frost_protection": 1}
    assert "secret_boiler" not in str(after["outage"])


async def test_device_demand_block_defaults_and_override(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Nothing learned: defaults; an override replaces them; shares stay <= 1."""
    from dataclasses import replace

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["learning"]["device_demand"]
    assert block["devices"] == {}
    assert block["resolved"]["boiler"]["source"] == "default"
    assert block["resolved"]["ev"]["source"] == "default"
    assert block["share_sum"] <= 1.0
    assert block["planning_state"]["boiler"] == "off"
    assert block["planning_state"]["airco"] == "off"
    assert block["boiler_legionella"] == {
        "last_cycle": None,
        "next_due": None,
        "peak_c": None,
        "window_count": 0,
        "by_step": None,
        "extra_kwh": {"learned": None, "default": 1.6, "used": 1.6},
        "cycles": [],
        "planned_by_ems": None,
    }
    assert block["role_sources_unmapped"] == []
    setup_integration.runtime_data._role_unmapped = ("sensor.x_kwh",)
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["learning"]["device_demand"]["role_sources_unmapped"] == [
        "sensor.x_kwh"
    ]
    setup_integration.runtime_data._role_unmapped = ()

    coordinator = setup_integration.runtime_data
    coordinator.ems_learned = replace(
        coordinator.ems_learned,
        extra={
            "device_demand": {
                "boiler": {
                    "kwh_per_day": 2.0,
                    "share_of_house_load": 0.3,
                    "confidence": 0.9,
                },
                "ev": {
                    "kwh_per_day": 8.0,
                    "share_of_house_load": 0.6,
                    "confidence": 0.2,
                },
            }
        },
    )
    coordinator.config = replace(coordinator.config, boiler_kwh_day_override=4.0)
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "learning"
    ]["device_demand"]
    assert block["devices"]["ev"]["value"] == 8.0
    assert block["devices"]["ev"]["kwh_per_day"] == 8.0
    assert block["devices"]["ev"]["unit"] == "kWh/day"
    assert block["resolved"]["boiler"]["kwh_per_day"] == 4.0
    assert block["resolved"]["boiler"]["unit"] == "kWh/day"
    assert block["devices"]["boiler"]["confidence"] == 0.9
    assert block["resolved"]["boiler"]["source"] == "override"
    assert block["resolved"]["boiler"]["value"] == 4.0
    assert block["resolved"]["ev"]["source"] == "default"  # low confidence
    assert block["share_sum"] == 0.9

    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "boiler_planning_enabled": True},
    )
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "learning"
    ]["device_demand"]
    assert block["planning_state"]["boiler"] == "no_temperature_signal"
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            "airco_planning_enabled": True,
            "airco_outdoor_temperature_entity": "sensor.airco_out",
            "airco_indoor_temperature_entity": "sensor.airco_in",
        },
    )
    hass.states.async_set("sensor.airco_out", "10.0")
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "learning"
    ]["device_demand"]
    assert block["planning_state"]["airco"] == "no_indoor_signal"


DEVICE_DEMAND_KEYS = {
    "devices",
    "resolved",
    "share_sum",
    "planning_state",
    "boiler_legionella",
    "boiler_power_levels",
    "boiler_thermal",
    "boiler_heatup_bands",
    "role_sources_unmapped",
    "boiler_role",
}
BOILER_ROLE_KEYS = {
    "sources",
    "mapped",
    "first_day",
    "complete_days",
    "kwh_last_7_days",
    "valid_quarters_last_7_days",
    "min_days_required",
    "learned",
}


async def test_device_demand_boiler_role_block_shape_and_no_ids(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Pin the device_demand key set and the nested boiler_role block."""
    from datetime import date

    from custom_components.alpha_ems_manager.storage import DayRecord

    coordinator = setup_integration.runtime_data
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "learning"
    ]["device_demand"]
    assert set(block) == DEVICE_DEMAND_KEYS
    assert block["boiler_role"] is None  # no boiler role on a synthetic install

    coordinator._role_entities = {"boiler": ("sensor.secret_boiler_power",)}
    record = DayRecord(day=date(2026, 12, 1), tz_key="UTC", interval_count=96)
    record.role_kwh["boiler"] = [0.25] * 96
    coordinator.store.days[record.day] = record
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    boiler = payload["learning"]["device_demand"]["boiler_role"]
    assert set(boiler) == BOILER_ROLE_KEYS
    assert boiler["sources"] == 1 and boiler["mapped"] is True
    assert boiler["complete_days"] == 1 and boiler["first_day"] == "2026-12-01"
    assert boiler["kwh_last_7_days"] == 24.0
    assert boiler["min_days_required"] == 7 and boiler["learned"] is False
    assert "sensor.secret_boiler_power" not in repr(
        payload["learning"]["device_demand"]
    )


async def test_device_demand_exposes_learned_legionella_energy(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Learned and default legionella energy sit in boiler_legionella."""
    import dataclasses

    coordinator = setup_integration.runtime_data
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["learning"]["device_demand"]["boiler_legionella"]
    assert block["extra_kwh"] == {"learned": None, "default": 1.6, "used": 1.6}
    state = coordinator.ems_learned
    coordinator.ems_learned = dataclasses.replace(
        state,
        extra={**state.extra, "boiler_legionella_learned": {"kwh": 2.2, "cycles": 3}},
    )
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["learning"]["device_demand"]["boiler_legionella"]
    assert block["extra_kwh"] == {"learned": 2.2, "default": 1.6, "used": 2.2}


async def test_device_demand_exposes_learned_boiler_power_levels(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The learned boiler levels and counts sit nested in device_demand."""
    import dataclasses

    coordinator = setup_integration.runtime_data
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "learning"
    ]["device_demand"]["boiler_power_levels"]
    assert {k: v for k, v in block.items() if k != "advice"} == {
        "heat_pump_kw": None,
        "element_kw": None,
        "heat_pump_quarters": None,
        "element_quarters": None,
        "element_peak_kw": None,
        "quarters_seen": None,
        "quarters_above_split": None,
        "days_seen": None,
        "element_peak_reason": "no_boiler_series",
        "configured_max_kw": block["configured_max_kw"],
        "measured_max_kw": None,
        "effective_kw": block["configured_max_kw"],
        "source": "option",
    }
    assert isinstance(block["configured_max_kw"], float)
    levels = {
        "heat_pump_kw": 0.55,
        "element_kw": 2.4,
        "heat_pump_quarters": 30,
        "element_quarters": 4,
        "element_peak_kw": 2.9,
        "quarters_seen": 120,
        "quarters_above_split": 4,
        "days_seen": 2,
    }
    state = coordinator.ems_learned
    coordinator.ems_learned = dataclasses.replace(
        state, extra={**state.extra, "boiler_power_levels": levels}
    )
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    got = payload["learning"]["device_demand"]["boiler_power_levels"]
    assert {k: got[k] for k in levels} == levels
    assert got["measured_max_kw"] == 2.9
    assert got["element_peak_reason"] == "learned"
    assert got["configured_max_kw"] == block["configured_max_kw"]
    assert "2.9" in got["advice"]
    # default option 2.0 is below the learned peak 2.9: the option is used
    assert got["configured_max_kw"] == 2.0
    assert got["source"] == "option" and got["effective_kw"] == 2.0


async def test_device_demand_exposes_learned_boiler_thermal(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The learned heat-up rate, loss, counts and confidence sit in device_demand."""
    import dataclasses

    coordinator = setup_integration.runtime_data
    keys = {
        "heat_kwh_el_per_k",
        "loss_per_step",
        "heating_episodes",
        "idle_stretches",
        "idle_transitions",
        "heat_confidence",
        "loss_confidence",
    }
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "learning"
    ]["device_demand"]["boiler_thermal"]
    assert block == dict.fromkeys(keys)
    learned = {
        "heat_kwh_el_per_k": 0.08,
        "loss_per_step": 0.003,
        "heating_episodes": 12,
        "idle_stretches": 9,
        "idle_transitions": 70,
        "heat_confidence": 1.0,
        "loss_confidence": 1.0,
        "stray": 1,
    }
    state = coordinator.ems_learned
    coordinator.ems_learned = dataclasses.replace(
        state, extra={**state.extra, "boiler_thermal": learned}
    )
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    got = payload["learning"]["device_demand"]["boiler_thermal"]
    assert set(got) == keys
    assert got["heat_kwh_el_per_k"] == 0.08 and got["idle_transitions"] == 70


async def test_device_demand_exposes_boiler_heatup_bands(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Both band values sit in device_demand, empty until learned."""
    import dataclasses

    coordinator = setup_integration.runtime_data
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "learning"
    ]["device_demand"]["boiler_heatup_bands"]
    empty = {"heat_kwh_el_per_k": None, "episodes": None, "confidence": None}
    assert block == {"split_c": None, "low": empty, "high": empty}
    learned = {
        "split_c": 55.0,
        "low": {"heat_kwh_el_per_k": 0.05, "episodes": 8, "confidence": 0.667},
        "high": {"heat_kwh_el_per_k": 0.07, "episodes": 6, "confidence": 0.5},
    }
    state = coordinator.ems_learned
    coordinator.ems_learned = dataclasses.replace(
        state, extra={**state.extra, "boiler_heatup_bands": learned}
    )
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    got = payload["learning"]["device_demand"]["boiler_heatup_bands"]
    assert got == learned


async def test_emergency_reserve_normal_block(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The normal reserve is listed with value, source and confidence."""
    from custom_components.alpha_ems_manager.ems.emergency_reserve.learned import (
        ReserveSuggestion,
    )

    coordinator = setup_integration.runtime_data
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "emergency_reserve_normal"
    ]
    assert set(block) == {"value", "source", "confidence"}
    assert block["source"] == "default"
    coordinator.learned_reserve = ReserveSuggestion(0.45, 4.5, "learned", 0.9)
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "emergency_reserve_normal"
    ]
    assert block == {"value": 45.0, "source": "learned", "confidence": 0.9}
    coordinator.config = dataclasses.replace(
        coordinator.config, emergency_reserve_override_percent=60.0
    )
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "emergency_reserve_normal"
    ]
    assert block["source"] == "override" and block["value"] == 60.0


LEARNER_KEYS = {
    "battery_round_trip",
    "battery_capacity",
    "emergency_reserve_normal",
    "heat_pump_cop",
    "forecast_sigma",
}


async def test_learning_learners_block_contract(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-1/AC-4: every learner has exactly the three pinned fields."""
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "learning"
    ]["learners"]
    assert set(block) == LEARNER_KEYS
    for entry in block.values():
        assert set(entry) == {"source", "confidence", "last_trusted_age_days"}
        assert entry["source"] in {"learned", "last_trusted", "default"}
    for name in LEARNER_KEYS - {"battery_round_trip"}:
        assert block[name]["last_trusted_age_days"] is None


async def test_learning_learners_reuse_reserve_and_round_trip(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The reserve entry follows the learned suggestion; override reads default."""
    from custom_components.alpha_ems_manager.ems.emergency_reserve.learned import (
        ReserveSuggestion,
    )

    coordinator = setup_integration.runtime_data
    coordinator.learned_reserve = ReserveSuggestion(0.45, 4.5, "learned", 0.9)
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "learning"
    ]["learners"]
    assert block["emergency_reserve_normal"] == {
        "source": "learned",
        "confidence": 0.9,
        "last_trusted_age_days": None,
    }
    coordinator.config = dataclasses.replace(
        coordinator.config, emergency_reserve_override_percent=60.0
    )
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "learning"
    ]["learners"]
    assert block["emergency_reserve_normal"]["source"] == "default"


async def test_learning_learners_missing_state_gives_none(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-3: missing learner state gives None fields and never an error."""
    coordinator = setup_integration.runtime_data
    coordinator.learned_battery = None
    coordinator.learned_reserve = None
    coordinator.ems_learned = None
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "learning"
    ]["learners"]
    assert set(block) == LEARNER_KEYS
    for entry in block.values():
        assert entry["source"] == "default"
        assert entry["confidence"] is None
        assert entry["last_trusted_age_days"] is None


def test_learner_entry_and_safe_wrapper_edge_cases() -> None:
    """A broken reader or junk values give None fields, not an exception."""
    from custom_components.alpha_ems_manager import diagnostics as diag

    def boom() -> dict:
        raise ValueError("synthetic")

    assert diag._safe_learner(boom) == {
        "source": "default",
        "confidence": None,
        "last_trusted_age_days": None,
    }
    entry = diag._learner_entry("last_trusted", float("nan"), 3)
    assert entry == {
        "source": "last_trusted",
        "confidence": None,
        "last_trusted_age_days": 3,
    }
    assert diag._learner_entry("override", True, True)["confidence"] is None


def test_purchase_class_counts_and_reserve_source_are_published() -> None:
    runner = _ran_runner(1)
    block = runner.diagnostics()
    assert block["purchase_class_counts"] is None
    assert block["reserve_source"] is None
    selector = LiveSelector()
    selector.purchase_class_counts["reserve_recovery"] = 2  # stored old name
    runner.non_steerable_source = selector
    runner._emergency.reserve_source = "fallback"
    block = runner.diagnostics()
    assert block["purchase_class_counts"] == {
        "financial": 0,
        "reserve_recovery_buy": 2,
        "precautionary_buy_blocked": 0,
    }
    assert block["reserve_source"] == "fallback"
    assert not list(_strings(block["purchase_class_counts"]))


def test_stored_old_reason_names_are_rendered_under_the_canonical_name() -> None:
    runner = _ran_runner(1)
    selector = LiveSelector()
    selector.purchase_class_counts = {
        "financial": 1,
        "reserve_recovery": 2,
        "precautionary_blocked": 3,
        "reserve_recovery_buy": 1,
    }
    runner.non_steerable_source = selector
    assert runner.diagnostics()["purchase_class_counts"] == {
        "financial": 1,
        "reserve_recovery_buy": 3,
        "precautionary_buy_blocked": 3,
    }


def test_reserve_recovery_block_is_none_before_a_run_and_numbers_after() -> None:
    runner = _ran_runner(1)
    assert runner.diagnostics()["reserve_recovery"] is None
    runner.recovery_status = {
        "active": True,
        "charge_only": True,
        "budget_kwh": 1.0,
        "measured_soc_kwh": 1.0,
        "floor_kwh": 2.0,
        "blocked_steps": 4,
    }
    block = runner.diagnostics()["reserve_recovery"]
    assert set(block) == {
        "active",
        "charge_only",
        "budget_kwh",
        "measured_soc_kwh",
        "floor_kwh",
        "blocked_steps",
    }
    assert not list(_strings(block))
    runner.recovery_plan = {
        "recovery_steps": 3,
        "current_reason_key": "reserve_recovery_buy",
        "remaining_budget_kwh": 0.5,
    }
    block = runner.diagnostics()["reserve_recovery"]
    assert set(block) == {
        "active",
        "charge_only",
        "budget_kwh",
        "measured_soc_kwh",
        "floor_kwh",
        "blocked_steps",
        "recovery_steps",
        "current_reason_key",
        "remaining_budget_kwh",
    }
    assert isinstance(block["recovery_steps"], int)
    assert list(_strings(block)) == ["reserve_recovery_buy"]
    runner.recovery_plan = None
    assert len(runner.diagnostics()["reserve_recovery"]) == 6


async def test_reserve_recovery_is_active_for_an_unblocked_low_start() -> None:
    from custom_components.alpha_ems_manager.ems.emergency_reserve import (
        recovery_status as rs,
    )
    from tests.ems import test_emergency_reserve_runtime as rt_tests

    out = await rt_tests._off(rt_tests._recovery_inputs(block=False))
    runner = _ran_runner(1)
    runner.recovery_status = rs.recovery_status(out.problem)
    block = runner.diagnostics()["reserve_recovery"]
    assert block["active"] is True
    assert block["budget_kwh"] > 0
    assert block["measured_soc_kwh"] == 1.0
    assert set(block) == {
        "active",
        "charge_only",
        "budget_kwh",
        "measured_soc_kwh",
        "floor_kwh",
        "blocked_steps",
    }


async def test_battery_capacity_block_shows_source_and_reason(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Capacity provenance reaches diagnostics: configured, learned, unconfirmed."""
    from types import SimpleNamespace

    coordinator = setup_integration.runtime_data
    coordinator.installation_profile = None

    coordinator.config = dataclasses.replace(
        coordinator.config, battery_capacity_kwh=None
    )
    coordinator.learned_battery = None
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "battery_capacity"
    ]
    assert block["value_kwh"] is None and block["source"] == "unconfirmed"
    assert block["confidence"] is None and block["reason"]

    coordinator.learned_battery = SimpleNamespace(capacity_kwh=7.5)
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "battery_capacity"
    ]
    assert (block["value_kwh"], block["source"]) == (7.5, "learned")
    assert block["confidence"] == "likely" and block["reason"] is None

    coordinator.config = dataclasses.replace(
        coordinator.config, battery_capacity_kwh=12.0
    )
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "battery_capacity"
    ]
    assert (block["value_kwh"], block["source"]) == (12.0, "configured")
    assert block["confidence"] == "certain"


def _scored_coord(**extra):
    return SimpleNamespace(ems_learned=SimpleNamespace(extra=extra))


def test_scored_quarters_counts_every_champion_quarter_of_a_split_day():
    import math
    from datetime import date

    from custom_components.alpha_ems_manager.diagnostics import (
        _load_scored_quarters,
    )
    from custom_components.alpha_ems_manager.ems_runtime.load_challenge import (
        LoadScoreDay,
    )

    acc = LoadScoreDay(date(2026, 1, 5), split=True)
    for q in range(96):
        acc.add(1.0, 1.5, math.nan if q < 60 else 0.5)
    from custom_components.alpha_ems_manager.ems_runtime.learned import (
        TREND_DAY_KEY,
    )

    coord = _scored_coord(**{TREND_DAY_KEY: acc.to_dict()})
    assert _load_scored_quarters(coord) == (96, "2026-01-05")


def test_scored_quarters_of_a_gate_day_and_of_missing_data():
    from datetime import date

    from custom_components.alpha_ems_manager.diagnostics import (
        _load_scored_quarters,
    )
    from custom_components.alpha_ems_manager.ems_runtime.learned import SCORE_KEY
    from custom_components.alpha_ems_manager.ems_runtime.load_challenge import (
        LoadScoreDay,
    )

    acc = LoadScoreDay(date(2026, 1, 5))
    for _ in range(40):
        acc.add(1.0, 1.5, 0.5)
    assert _load_scored_quarters(_scored_coord(**{SCORE_KEY: acc.to_dict()})) == (
        40,
        "2026-01-05",
    )
    assert _load_scored_quarters(_scored_coord()) == (0, None)
    assert _load_scored_quarters(_scored_coord(**{SCORE_KEY: {"day": "x"}})) == (
        0,
        None,
    )


async def test_runtime_store_block_has_nested_evidence_counts_only(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator.evidence_store.merge_section(
        coordinator.evidence_store._now().date().isoformat(), "plan", {"x": 1}
    )
    report = await async_get_config_entry_diagnostics(hass, setup_integration)
    evidence = report["ems_runtime_store"]["evidence"]
    assert set(evidence) == {
        "partitions",
        "read_only_partitions",
        "sections",
        "refused",
        "sections_written",
        "evaluation_days",
        "regret_days",
        "findings_quarter",
        "findings_day",
        "quarters_recorded",
        "quarters_filled",
    }
    block = report["ems_runtime_store"]
    assert block["load_scored_quarters_today"] >= 0
    assert "load_scored_day" in block
    assert block["load_min_scored_quarters"] == 20
    assert evidence["sections"] == 1 and evidence["refused"] == 0
    assert evidence["evaluation_days"] == 0
    assert evidence["findings_quarter"] == 0 and evidence["findings_day"] == 0
    coordinator.evidence_store.merge_section(
        coordinator.evidence_store._now().date().isoformat(), "evaluation", {"x": 1}
    )
    report = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert report["ems_runtime_store"]["evidence"]["evaluation_days"] == 1
    assert all(isinstance(v, int) for v in evidence.values())


_PLAN_INPUTS_KEYS = {
    "retained_records",
    "days",
    "oldest",
    "newest",
    "approx_bytes",
    "steps_per_record",
    "last_trigger",
    "written",
    "refused",
}


def _plan_record(t: str, *, steps: int = 96) -> dict:
    return {
        "v": 1,
        "t": t,
        "trigger": "price_set",
        "steps": steps,
        "step_h": 0.25,
        "soc0_kwh": 5.0,
        "wear_eur_per_dc_kwh": 0.02,
        "hurdle_eur_kwh": 0.01,
        "hold_threshold_eur_kwh": 0.03,
        "min_charge_net_benefit_eur": 0.0,
        "export_margin_eur_kwh": [0.1] * steps,
        "rows": [[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7]] * steps,
    }


async def test_plan_inputs_block_empty_store(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    report = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = report["ems_runtime_store"]["plan_inputs"]
    assert set(block) == _PLAN_INPUTS_KEYS
    assert block["retained_records"] == 0 and block["days"] == 0
    assert block["oldest"] is None and block["newest"] is None
    assert "latest" not in block


async def test_plan_inputs_block_two_records_scalars_only(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    store = setup_integration.runtime_data.evidence_store
    day = store._now().date().isoformat()
    assert store.append_plan_input(day, _plan_record(f"{day}T01:00:00+00:00"))
    assert store.append_plan_input(day, _plan_record(f"{day}T02:00:00+00:00"))
    report = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = report["ems_runtime_store"]["plan_inputs"]
    assert set(block) == _PLAN_INPUTS_KEYS | {"latest"}
    assert block["retained_records"] == 2 and block["days"] == 1
    assert block["oldest"] == f"{day}T01:00:00+00:00"
    assert block["newest"] == f"{day}T02:00:00+00:00"
    assert block["steps_per_record"] == 96 and block["last_trigger"] == "price_set"
    assert block["latest"]["soc0_kwh"] == 5.0
    assert block["latest"]["export_margin_eur_kwh"] is None
    assert not any(isinstance(v, (list, dict)) for v in block["latest"].values())


async def test_plan_inputs_block_48_records_is_at_most_2kb(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    store = setup_integration.runtime_data.evidence_store
    day = store._now().date().isoformat()
    for i in range(48):
        store.append_plan_input(day, _plan_record(f"{day}T00:{i:02d}:00+00:00"))
    report = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = report["ems_runtime_store"]["plan_inputs"]
    assert block["retained_records"] == 48
    assert len(json.dumps(block)) <= 2048


async def test_plan_inputs_block_survives_a_failing_store(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    store = setup_integration.runtime_data.evidence_store

    def boom() -> list[str]:
        raise RuntimeError("store down")

    store.days = boom
    report = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = report["ems_runtime_store"]["plan_inputs"]
    assert isinstance(block["reason"], str) and "not available" in block["reason"]


async def test_decision_records_rule_points_to_plan_inputs(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    report = await async_get_config_entry_diagnostics(hass, setup_integration)

    def find(value):
        if isinstance(value, dict):
            if "decision_records" in value:
                return value["decision_records"]
            for v in value.values():
                if (hit := find(v)) is not None:
                    return hit
        return None

    rule = find(report)["rule"]
    assert "ems_runtime_store.plan_inputs" in rule
    assert "per Stage-A refresh" not in rule and "replay harness" not in rule


async def test_battery_efficiency_resolved_reports_source_confidence_and_age(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-5: ``resolved`` has stable keys; a held value shows its age."""
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    from custom_components.alpha_ems_manager.ems.forecast.battery_learn import (
        BatteryEstimate,
    )

    day = dt_util.now().date() - timedelta(days=3)
    coordinator = setup_integration.runtime_data
    coordinator.learned_battery = BatteryEstimate(
        30.0,
        0.5,
        9.0,
        confidence={"round_trip": 0.9},
        windows_valid=6,
        last_trusted={"value_pct": 84.0, "confidence": 0.8, "day": day.isoformat()},
    )
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    resolved = payload["battery_efficiency"]["resolved"]
    assert set(resolved) == {
        "value",
        "source",
        "confidence",
        "last_trusted_age_days",
        "not_used_reason",
    }
    assert resolved["source"] == "last_trusted"
    assert resolved["last_trusted_age_days"] == 3
    assert resolved["confidence"] == 0.8
    assert resolved["not_used_reason"] == "out_of_range"
    assert resolved["value"] == 84.0


async def test_battery_efficiency_counter_side_block_keys_are_pinned(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Both counters set, no window yet: not computed with a reason; keys pinned."""
    coordinator = setup_integration.runtime_data
    coordinator.config = dataclasses.replace(
        coordinator.config,
        battery_charge_energy_entity="sensor.bat_charge",
        battery_discharge_energy_entity="sensor.bat_discharge",
    )
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["battery_efficiency"]["counter_side"]
    assert set(block) == {
        "label",
        "reason",
        "side",
        "window_hours",
        "round_trip",
        "charge_counter_configured",
        "discharge_counter_configured",
    }
    assert set(block["round_trip"]) == {
        "value",
        "source",
        "confidence",
        "eta_i",
        "reason",
    }
    assert block["round_trip"]["source"] is None
    assert block["round_trip"]["reason"] == "side_undetermined"
    assert block["label"] == "not computed"
    assert block["reason"] == "window_too_short"
    assert block["side"] == "undetermined"
    assert block["charge_counter_configured"] is True


async def test_battery_efficiency_counter_side_verdict_is_derived(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.ems.insight.counter_side import (
        CounterSample,
    )

    coordinator = setup_integration.runtime_data
    coordinator.config = dataclasses.replace(
        coordinator.config,
        battery_charge_energy_entity="sensor.bat_charge",
        battery_discharge_energy_entity="sensor.bat_discharge",
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
    )
    coordinator.battery_counter_window._samples = [
        CounterSample(0.0, 100.0, 50.0, 4.0, 0.0, 0.0),
        CounterSample(2.0, 104.0, 51.0, 7.0, 4.5, 0.8),
        CounterSample(4.0, 108.0, 52.0, 10.0, 9.0, 1.5),
    ]
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["battery_efficiency"]["counter_side"]
    assert block["label"] == "derived"
    assert block["side"] == "dc"
    assert block["window_hours"] == 4.0


def test_achievable_power_block_has_pinned_keys() -> None:
    from custom_components.alpha_ems_manager.ems.insight.achievable_power import (
        AchievablePowerState,
    )

    block = AchievablePowerState().diagnostics()
    assert set(block) == {
        "min_quarters",
        "bands",
        "applied_by",
        "charge_ceiling_bands",
    }
    assert block["charge_ceiling_bands"] == []
    assert block["applied_by"] == {
        "charge": {"source": "not computed", "reason": "no_plan_yet"},
        "discharge": {"source": "not computed", "reason": "no_plan_yet"},
        "bms_limit": "not applicable",
    }
    state = AchievablePowerState()
    state.apply_limits(50.0, 5.0, 5.0)
    applied = state.diagnostics()["applied_by"]
    assert set(applied) == {"charge", "discharge", "bms_limit"}
    assert applied["charge"] == {
        "source": "configured",
        "reason": "insufficient_evidence",
        "auto_applied": False,
        "capped_by_max_reduction": False,
        "guard_reason": None,
    }
    assert applied["charge"]["auto_applied"] is False
    assert applied["charge"]["capped_by_max_reduction"] is False
    assert applied["charge"]["guard_reason"] is None
    for band in block["bands"].values():
        assert set(band) == {"limit_kw", "status", "reason", "confirmations"}
    assert block["bands"]["charge_90_94"]["status"] == "not computed"
    assert block["bands"]["charge_90_94"]["reason"] == "insufficient_evidence"


async def test_diagnostics_show_the_charge_ceiling_table(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from datetime import UTC, timedelta

    from homeassistant.util import dt as dt_util

    from custom_components.alpha_ems_manager.ems.forecast.power_learn import (
        BandEntry,
        band_key,
    )
    from custom_components.alpha_ems_manager.ems.insight.achievable_power import (
        CHARGE_POWER_MARGIN_FRACTION,
        AchievablePowerState,
    )

    coordinator = setup_integration.runtime_data
    configured = coordinator.config.battery_max_charge_kw
    assert configured
    state = AchievablePowerState()
    state.bands[band_key("charge", 95.0)] = BandEntry(
        limit_kw=configured / 4,
        confirmations=3,
        last_evidence=dt_util.utcnow().astimezone(UTC) - timedelta(minutes=1),
    )
    coordinator.achievable_power = state
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "achievable_power"
    ]
    assert block["charge_ceiling_bands"] == [
        {
            "band_start_percent": 94.0,
            "kw": configured / 4 * (1.0 - CHARGE_POWER_MARGIN_FRACTION),
        }
    ]
    assert block["applied_by"]["bms_limit"] == "not applicable"


def test_wear_exposure_block_has_pinned_keys() -> None:
    from custom_components.alpha_ems_manager.ems.insight.wear_exposure import (
        WearExposureState,
    )

    state = WearExposureState()
    empty = state.summary(10.0)
    assert set(empty) == {
        "window_days",
        "days",
        "quarters_measured",
        "quarters_missing",
        "status",
        "reason",
        "temperature_c",
    }
    state.record_quarter("2026-01-01", 50.0, 1.0, 10.0)
    block = state.summary(10.0)
    assert set(block) == {
        "window_days",
        "days",
        "quarters_measured",
        "quarters_missing",
        "status",
        "equivalent_cycles",
        "c_rate_mean",
        "c_rate_p95",
        "c_rate_label",
        "high_soc_hours",
        "low_soc_hours",
        "high_soc_edge_percent",
        "low_soc_edge_percent",
        "temperature_c",
    }
    assert block["c_rate_label"] == "derived"


def test_advice_block_has_pinned_keys() -> None:
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems.insight.advice import AdviceState

    block = AdviceState().diagnostics(datetime(2026, 1, 1, tzinfo=UTC))
    assert set(block) == {"note", "min_days", "entries"}
    entry = block["entries"]["reserve"]
    assert set(entry) == {
        "topic",
        "value",
        "evidence_days",
        "confidence",
        "reason",
        "expires",
    }
    assert entry["value"].startswith("not computed")


async def test_evidence_diagnostics_count_stored_findings(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    store = coordinator.evidence_store
    from datetime import timedelta

    today = store._now().date()
    found = {
        "day": {"regret_eur": 0.7, "label": "model", "reason": "dominant_forecast"},
        "quarters": {
            "00:00": {
                "regret_eur": 0.2,
                "label": "model",
                "reason": "dominant_forecast",
            },
            "00:15": {
                "regret_eur": -0.3,
                "label": "model",
                "reason": "dominant_model_threshold",
            },
        },
    }
    quiet = {"day": {"listed": False}, "quarters": {}}
    unavailable = {
        "day": {"label": "not computed", "reason": "x"},
        "quarters": {"label": "not computed", "reason": "split_unavailable"},
    }
    for offset, payload in enumerate((found, quiet, unavailable)):
        day = (today - timedelta(days=offset)).isoformat()
        assert store.merge_section(day, "findings", payload)
    report = await async_get_config_entry_diagnostics(hass, setup_integration)
    evidence = report["ems_runtime_store"]["evidence"]
    assert evidence["findings_quarter"] == 2
    assert evidence["findings_day"] == 1


def test_decision_row_fields_are_documented() -> None:
    from custom_components.alpha_ems_manager.ems.insight.decision_row import FIELDS

    root = Path(__file__).resolve().parent.parent / "docs"
    inventory = (root / "LEARNED_DATA_INVENTORY.md").read_text(encoding="utf-8")
    for name in FIELDS:
        assert f"`{name}`" in inventory, name


async def test_diagnostics_show_the_lp_charge_ceiling_table_is_active(
    hass: HomeAssistant, setup_integration: MockConfigEntry, monkeypatch
) -> None:
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems.assets.battery import (
        BatterySpec,
        EfficiencyBand,
    )
    from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
    from custom_components.alpha_ems_manager.ems.optimizer import (
        Problem,
        solve_plan,
    )
    from custom_components.alpha_ems_manager.ems_plan_view import build_plan_view

    coordinator = setup_integration.runtime_data
    table = ((0.0, 9.5), (90.0, 9.5), (94.0, 6.0), (97.0, 2.5))
    views = {}
    for name, bands in (("on", table), ("off", ())):
        battery = BatterySpec(
            capacity_kwh=20.0,
            max_charge_kw=9.5,
            max_discharge_kw=10.0,
            bands=(EfficiencyBand(10.0, 0.97, 0.97),),
            charge_ceiling_bands=bands,
        )
        problem = Problem(
            steps=8,
            step_h=0.25,
            import_price=[0.2] * 8,
            export_price=[0.05] * 8,
            load_kwh=[0.2] * 8,
            pv_kwh=[0.0] * 8,
            battery=battery,
            inverter=InverterSpec(max_ac_kw=20.0, curtail_supported=False),
            soc0_kwh=10.0,
        )
        views[name] = build_plan_view(
            solve_plan(problem), problem, datetime(2026, 1, 1, 0, 5, tzinfo=UTC)
        )
    for name, active in (("on", True), ("off", False)):
        monkeypatch.setattr(coordinator, "lp_plan_view", lambda n=name: views[n])
        block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
            "charge_ceiling"
        ]
        assert block["lp_ceiling_table_active"] is active
        segments = block["lp_ceiling_envelope_segments"]
        assert segments == views[name].ceiling_envelope_segments
        assert (segments > 0) is active


async def test_diagnostics_finance_rows_show_the_discharge_fields(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.ems.insight import day_history

    coordinator = setup_integration.runtime_data
    row = day_history.encode_row(
        day_history.build_day_row(
            "2026-06-01",
            "1.0.0",
            None,
            None,
            "",
            None,
            0.4,
            0.5,
            discharge_value_eur=1.5,
            discharge_wear_eur=0.4,
            discharge_saving_eur=1.1,
        )
    )
    assert coordinator.finance_day_store.put_row("2026-06-01", row)
    report = await async_get_config_entry_diagnostics(hass, setup_integration)
    shown = report["finance_days"]["rows"][-1]
    assert shown["discharge_value_eur"] == 1.5
    assert shown["discharge_wear_eur"] == 0.4
    assert shown["discharge_saving_eur"] == 1.1


def test_hold_value_shadow_block_reports_shadow_and_real_decision() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import (
        _hold_value_shadow_block,
    )
    from custom_components.alpha_ems_manager.ems.insight.hold_value_shadow import (
        worthy_shadow,
    )

    shadow = worthy_shadow(False, 0.5, 3600, 0.10, 4, False)
    block = _hold_value_shadow_block(SimpleNamespace(hold_value_shadow=shadow))
    assert block["hold_value_eur_shadow"] == 0.5
    assert block["worthy_with_hold_value_shadow"] is True
    assert block["worthy_real"] is False
    empty = _hold_value_shadow_block(SimpleNamespace())
    assert empty["hold_value_eur_shadow"] is None
    assert empty["hold_value_reason"] == "not_evaluated"


def _hold_rows() -> list[dict]:
    from custom_components.alpha_ems_manager.ems.insight.decision_row import (
        append_hold,
        build_decision_row,
    )
    from custom_components.alpha_ems_manager.ems.insight.hold_settlement import (
        HoldDecision,
        HoldSettlement,
        encode_settlement,
    )

    def hold(eur, reason=None):
        decision = HoldDecision("q1", "q2", 50.0, 40.0, 1.0)
        return encode_settlement(HoldSettlement(decision, None, None, eur, reason))

    first = build_decision_row("2026-12-01", {})
    filled = {**hold(1.0), "leak_kwh": 0.5, "leak_eur_indicative": 0.07}
    first["holds"] = append_hold(append_hold(None, filled), hold(None, "no_soc"))
    second = build_decision_row("2026-12-02", {})
    second["holds"] = append_hold(None, hold(3.0))
    return [first, second, build_decision_row("2026-12-03", {})]


HOLD_BLOCK_KEYS = {
    "schema",
    "rows_stored",
    "days_with_holds",
    "holds",
    "settled",
    "unknown",
    "mean_settlement_eur",
    "total_settlement_eur",
    "recent",
    "reason",
}


async def test_hold_settlements_block_is_reported(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    rows = _hold_rows()
    coordinator = setup_integration.runtime_data
    coordinator.decision_day_store = SimpleNamespace(rows=lambda: rows)
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["hold_settlements"]
    assert set(block) == HOLD_BLOCK_KEYS
    assert block["rows_stored"] == 3 and block["days_with_holds"] == 2
    assert (block["holds"], block["settled"], block["unknown"]) == (3, 2, 1)
    assert block["mean_settlement_eur"] == 2.0
    assert block["total_settlement_eur"] == 4.0
    assert block["reason"] is None
    assert [h["date"] for h in block["recent"]] == ["2026-12-01"] * 2 + ["2026-12-02"]
    first = block["recent"][0]
    assert first["basis"] == "price_comparison"
    assert (first["leak_kwh"], first["leak_eur_indicative"]) == (0.5, 0.07)
    assert first["leak_reason"] is None
    assert block["recent"][1]["leak_kwh"] is None
    assert block["schema"] == 4
    for lang in ("en", "nl"):
        text = (
            Path(__file__).parent.parent / "docs" / lang / "diagnostics.md"
        ).read_text(encoding="utf-8")
        assert "`hold_settlements`" in text
        assert [k for k in HOLD_BLOCK_KEYS if f"`{k}`" not in text] == []


def test_hold_settlements_block_edge_states() -> None:
    from custom_components.alpha_ems_manager.diagnostics import _hold_settlements_block

    assert _hold_settlements_block(SimpleNamespace())["reason"]

    def broken():
        raise OSError

    bad = _hold_settlements_block(
        SimpleNamespace(decision_day_store=SimpleNamespace(rows=broken))
    )
    assert bad["reason"] and bad["mean_settlement_eur"] is None
    empty = _hold_settlements_block(
        SimpleNamespace(decision_day_store=SimpleNamespace(rows=lambda: []))
    )
    assert empty["mean_settlement_eur"] is None and empty["holds"] == 0
    only_unknown = _hold_rows()[:1]
    only_unknown[0]["holds"] = only_unknown[0]["holds"][1:]
    block = _hold_settlements_block(
        SimpleNamespace(decision_day_store=SimpleNamespace(rows=lambda: only_unknown))
    )
    # unsettled holds are unknown, never a 0 mean
    assert block["mean_settlement_eur"] is None
    assert (block["holds"], block["unknown"]) == (1, 1)
    assert block["reason"] == "all holds unsettled"


def test_hold_settlements_is_read_only() -> None:
    from custom_components.alpha_ems_manager.diagnostics import _hold_settlements_block

    class Store:
        def rows(self):
            return _hold_rows()

        def __getattr__(self, name):  # any save/update call would land here
            raise AssertionError(name)

    _hold_settlements_block(SimpleNamespace(decision_day_store=Store()))


async def test_diagnostics_windows_carry_ev_session_kpis(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    from custom_components.alpha_ems_manager.ems.ev.sessions import ChargeSession

    today = dt_util.now().date()
    sessions = []
    for days_ago, kwh in ((1, 60.0), (2, 60.0), (3, 60.0)):
        day = today - timedelta(days=days_ago)
        start = datetime(day.year, day.month, day.day, 23, 0)
        sessions.append(
            ChargeSession(
                start,
                start.weekday(),
                23,
                kwh,
                10.0,
                "winter",
                plug_in=None,
                run_end=start,
                charging_min=360.0,
                soc_plug_in=20.0,
                soc_unplug=80.0,
                power_max_kw=10.0,
                plan={"kwh": 62.0, "kwh_per_pct": 1.2, "start": start.isoformat()},
            )
        )
    setup_integration.runtime_data.ev_sessions = sessions
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["performance_windows"]["7"]["ev_sessions"]
    assert block["sessions"] == 3
    kpi = block["kpis"]["kwh_per_pct_delta_mean"]
    assert kpi["status"] == "known"
    assert kpi["value"] == pytest.approx(-0.2)
    assert kpi["n_days"] == 3


def test_gap_per_quarter_is_bounded_to_the_newest_rows_with_a_total() -> None:
    from custom_components.alpha_ems_manager.diagnostics import (
        GAP_PER_QUARTER_SHOWN,
        _bound_gap_per_quarter,
    )

    rows = [{"quarter_utc": str(i)} for i in range(192)]
    out = _bound_gap_per_quarter({"per_quarter": rows, "per_day": []})
    assert out["per_quarter"] == rows[-GAP_PER_QUARTER_SHOWN:]
    assert len(out["per_quarter"]) == 16
    assert out["per_quarter_total"] == 192
    assert out["per_day"] == []
    assert len(rows) == 192  # the input is not mutated
    assert _bound_gap_per_quarter({"per_quarter": []})["per_quarter_total"] == 0


async def test_diagnostics_ev_sessions_show_start_plan_count_and_total(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-5: entry count and total kWh of the frozen start plan."""
    coordinator = setup_integration.runtime_data
    plan = {
        "start_plan": [
            {"slot": f"2030-01-01T08:{m:02d}:00+00:00", "kwh": 1.5, "price": 0.2}
            for m in (0, 15, 30)
        ]
    }
    coordinator.ev_start_plan_snapshot = lambda: plan
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["ev_sessions"]["start_plan"] == {"entries": 3, "total_kwh": 4.5}


_FORECAST_ARCHIVE_KEYS = {
    "retention_days",
    "max_records_per_day",
    "max_bytes_per_day",
    "days",
    "records",
    "approx_bytes",
    "oldest",
    "newest",
    "schema_counts",
    "price_estimated_quarters",
    "price_published_quarters",
    "price_unknown_quarters",
    "temperature_known_quarters",
    "temperature_missing_quarters",
    "refused_over_budget",
    "latest_quarters",
}


def _v2_record(t: str, steps: int = 120) -> dict:
    rec = _plan_record(t, steps=steps)
    rec.update(
        {
            "v": 2,
            "start": f"{t[:10]}T00:00:00+00:00",
            "columns": [
                "load",
                "pv",
                "import",
                "export",
                "charge",
                "discharge",
                "soc",
                "market_price",
                "price_estimated",
                "temperature_c",
            ],
            "rows": [[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.25, 1, None]] * steps,
        }
    )
    return rec


async def test_forecast_archive_block_populated_v1_and_v2(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    store = setup_integration.runtime_data.evidence_store
    day = dt_util.now().date().isoformat()
    assert store.append_plan_input(day, _plan_record(f"{day}T01:00:00+00:00"))
    assert store.append_plan_input(day, _v2_record(f"{day}T02:00:00+00:00"))
    report = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = report["ems_runtime_store"]["forecast_archive"]
    assert set(block) == _FORECAST_ARCHIVE_KEYS
    assert block["schema_counts"] == {"1": 1, "2": 1}
    assert block["records"] == 2 and block["days"] == 1
    assert block["retention_days"] == 28 and block["max_records_per_day"] == 48
    assert block["price_estimated_quarters"] == 120
    assert block["temperature_missing_quarters"] == 120
    assert block["temperature_known_quarters"] == 0
    assert len(block["latest_quarters"]) == 96
    first = block["latest_quarters"][0]
    assert first == {
        "start": f"{day}T00:00:00+00:00",
        "price": 0.3,
        "market": 0.25,
        "estimated": True,
        "temperature_c": None,
    }
    assert block["latest_quarters"][1]["start"] == f"{day}T00:15:00+00:00"
    series = [k for k, v in block.items() if isinstance(v, list)]
    assert series == ["latest_quarters"]


async def test_forecast_archive_block_v1_latest_is_unknown(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    store = setup_integration.runtime_data.evidence_store
    day = dt_util.now().date().isoformat()
    store.append_plan_input(day, _plan_record(f"{day}T01:00:00+00:00", steps=4))
    report = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = report["ems_runtime_store"]["forecast_archive"]
    assert block["price_unknown_quarters"] == 4
    assert block["temperature_missing_quarters"] == 4


async def test_forecast_archive_block_without_store_has_reason() -> None:
    from custom_components.alpha_ems_manager.diagnostics import (
        forecast_archive_diagnostics,
    )

    block = forecast_archive_diagnostics(SimpleNamespace(evidence_store=None))
    assert set(block) == {"reason"}
    assert set(forecast_archive_diagnostics(SimpleNamespace())) == {"reason"}


def test_hold_value_shadow_block_shows_old_and_corrected_side_by_side() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import (
        _hold_value_shadow_block,
    )
    from custom_components.alpha_ems_manager.ems.insight.hold_value_shadow import (
        worthy_shadow,
    )

    empty = _hold_value_shadow_block(SimpleNamespace(hold_value_shadow=None))
    assert empty["hold_value_eur_old"] is None
    assert empty["hold_value_eur_corrected"] is None
    assert empty["option_on"] is None
    shadow = worthy_shadow(False, 0.15, 3600.0, 0.10, 4, False, 1.35, 0.15, False)
    block = _hold_value_shadow_block(SimpleNamespace(hold_value_shadow=shadow))
    assert block["hold_value_eur_old"] == 1.35
    assert block["hold_value_eur_corrected"] == 0.15
    assert block["option_on"] is False


def test_write_budget_shadow_block_unavailable_without_store() -> None:
    from custom_components.alpha_ems_manager.diagnostics import (
        _write_budget_shadow_block,
    )

    assert _write_budget_shadow_block(SimpleNamespace()) == {"available": False}
    bad = SimpleNamespace(
        write_budget_shadow_store=object(), write_budget_shadow_days=5
    )
    assert _write_budget_shadow_block(bad)["recent_days"] == {}


def test_write_budget_shadow_block_carries_exactly_the_documented_keys() -> None:
    from homeassistant.util import dt as dt_util

    from custom_components.alpha_ems_manager.diagnostics import (
        WRITE_BUDGET_SHADOW_KEYS,
        _write_budget_shadow_block,
    )

    today = dt_util.now().date().isoformat()
    figures = {
        "extra_financial_writes": 2,
        "within_budget": False,
        "extra_value_eur": 0.37,
        "reserve_or_floor_violations": 0,
        "hold_discharge_violations": 1,
        "night_charge_or_emergency_conflicts": 0,
        "surplus": "dropped",
    }
    coordinator = SimpleNamespace(
        write_budget_shadow_store=object(),
        write_budget_shadow_days={today: figures, "2020-01-01": figures},
        config=SimpleNamespace(financial_raise_min_benefit_floor=True),
    )
    block = _write_budget_shadow_block(coordinator)
    assert block["available"] is True
    assert block["steers_nothing"] is True
    assert tuple(block["today"]) == (*WRITE_BUDGET_SHADOW_KEYS, "scenarios")
    assert block["today"]["extra_value_eur"] == 0.37
    assert set(block["recent_days"]) == {"2020-01-01"}
    assert tuple(block["recent_days"]["2020-01-01"]) == (
        *WRITE_BUDGET_SHADOW_KEYS,
        "scenarios",
    )
    assert block["options"] == {
        "financial_raise_min_benefit_floor": True,
        "release_last_slot_without_night_charge": False,
    }


async def test_price_estimate_check_block_is_reported(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["price_estimate_check"]
    assert set(block) == {
        "days",
        "mean_bias_eur_kwh",
        "estimated_quarters",
        "grid_import_kwh_on_estimated",
        "reason",
        "rows",
    }
    assert len(block["rows"]) <= 14
    json.dumps(block)


def _hold_amounts_coord(*, plan, cumulative_on, worthy, old=1.6, new=1.2):
    from types import SimpleNamespace

    return SimpleNamespace(
        config=SimpleNamespace(
            hold_value_cumulative=cumulative_on, hold_value_worthy=worthy
        ),
        holding_benefit={"benefit_eur": old, "benefit_cumulative_eur": new},
        decision_explanation=SimpleNamespace(
            benefit_eur=plan, display_benefit_eur=0.36
        ),
    )


@pytest.mark.parametrize("worthy", [False, True])
@pytest.mark.parametrize("cumulative_on", [False, True])
@pytest.mark.parametrize("plan", [None, 0.0, 0.5])
def test_hold_amounts_block_matches_gate(plan, cumulative_on, worthy) -> None:
    from custom_components.alpha_ems_manager.coordinator import (
        _hold_gate_benefit,
        _holding_values,
    )
    from custom_components.alpha_ems_manager.diagnostics import _hold_amounts_block

    coord = _hold_amounts_coord(plan=plan, cumulative_on=cumulative_on, worthy=worthy)
    block = _hold_amounts_block(coord)
    assert block["hold_value_gate_eur"] == _hold_gate_benefit(coord, worthy)
    old, new = _holding_values(coord)
    assert block["hold_value_uncapped_eur"] == old
    assert block["hold_value_cumulative_eur"] == new
    assert block["display_multiday_net_eur"] == 0.36
    holding = "holding_value_cumulative" if cumulative_on else "holding_value_legacy"
    if plan == 0.5 or (plan == 0.0 and not worthy):
        assert block["gate_source"] == "plan_benefit"
    else:
        assert block["gate_source"] == holding


def test_hold_amounts_block_missing_inputs_give_none() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _hold_amounts_block

    block = _hold_amounts_block(SimpleNamespace())
    assert block == {
        "hold_value_gate_eur": None,
        "gate_source": None,
        "display_multiday_net_eur": None,
        "hold_value_cumulative_eur": None,
        "hold_value_uncapped_eur": None,
    }
