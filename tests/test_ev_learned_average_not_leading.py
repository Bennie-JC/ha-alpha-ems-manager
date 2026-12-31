"""EV plan inputs record (#5121) and guard: the learned average never leads (D-0553)."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.ev.input_record import (
    KEEP_DAYS,
    keep_recent,
)
from custom_components.alpha_ems_manager.ems.ev.sessions import (
    ChargeSession,
    season_key,
)
from custom_components.alpha_ems_manager.ems.planner.ev_inputs import EvState

from .test_ev_charge_now import _P, NOW, OPTS, _Inp

SOC_OPTS = {
    **OPTS,
    "ev_control_stage": "live",
    "ev_soc_entity": "sensor.audi_soc",
    "ev_battery_kwh": 80.0,
    "ev_target_soc": 0.8,
}
STATE = EvState(True, soc=40.0, soc_health="ok", connected_source="ev_state_entity")


def _sessions(kwh: float, days: int = 60) -> list[ChargeSession]:
    out = []
    for i in range(1, days + 1):
        start = NOW - timedelta(days=i)
        out.append(
            ChargeSession(
                start=start,
                weekday=start.weekday(),
                start_hour=18,
                kwh=kwh,
                peak_kw=7.0,
                season=season_key(start),
            )
        )
    return out


def _run(monkeypatch, sessions, state=STATE, options=SOC_OPTS):
    monkeypatch.setattr(ems_runner, "ev_options", lambda c: options)
    monkeypatch.setattr(ems_runner, "read_ev_state", lambda *a: state)
    coordinator = SimpleNamespace(
        data={"outage": {"state": "normal"}},
        ev_charge_now=False,
        hass=None,
        ev_sessions=sessions,
    )
    runner = ems_runner.ShadowRunner()
    result = runner._with_ev(coordinator, NOW, _Inp(_P()))
    return runner, result


def test_learned_average_does_not_change_ev_need_or_plan(monkeypatch):
    runs = [_run(monkeypatch, s) for s in (None, _sessions(0.5), _sessions(200.0))]
    specs = [r._ev_spec for r, _ in runs]
    assert specs[0] is not None and specs[0].required_kwh > 0.0
    assert specs[0] == specs[1] == specs[2]
    assert runs[0][0].ev_reason == runs[1][0].ev_reason == runs[2][0].ev_reason
    loads = [res.problem.loads for _, res in runs]
    assert loads[0] == loads[1] == loads[2]
    learned = [
        r.ev_input_days[NOW.date().isoformat()]["learned_avg_kwh"] for r, _ in runs
    ]
    assert learned[0]["value"] is None and learned[0]["reason"] == "no_learned_sessions"
    assert learned[1]["value"] != learned[2]["value"]
    assert all(
        r.ev_input_days[NOW.date().isoformat()]["learned_average_leads"] is False
        for r, _ in runs
    )


def test_record_has_inputs_with_sources(monkeypatch):
    runner, _ = _run(monkeypatch, _sessions(10.0))
    rec = runner.ev_input_days[NOW.date().isoformat()]
    assert rec["audi_soc_pct"] == {"value": 40.0, "source": "measured", "reason": None}
    assert rec["plugged_in"]["value"] is True
    assert rec["plugged_in"]["source"] == "ev_state_entity"
    assert rec["wanted_soc_pct"]["value"] == 80.0
    assert rec["wanted_soc_pct"]["source"] == "option"
    assert rec["available_min"]["value"] > 0
    assert rec["available_min"]["source"] == "plan"
    assert rec["learned_avg_kwh"]["source"] == "ev_sessions"
    assert rec["learned_avg_kwh"]["value"] > 0


def test_missing_inputs_show_named_reason_not_zero(monkeypatch):
    state = EvState(True, soc=None, soc_health="unavailable")
    runner, _ = _run(monkeypatch, None, state=state)
    rec = runner.ev_input_days[NOW.date().isoformat()]
    assert rec["audi_soc_pct"]["value"] is None
    assert rec["audi_soc_pct"]["reason"] == "soc_unavailable"
    assert rec["audi_soc_pct"]["source"] == "none"
    assert rec["learned_avg_kwh"]["value"] is None
    no_entity = {k: v for k, v in SOC_OPTS.items() if k != "ev_soc_entity"}
    runner, _ = _run(monkeypatch, None, state=EvState(True), options=no_entity)
    rec = runner.ev_input_days[NOW.date().isoformat()]
    assert rec["audi_soc_pct"]["reason"] == "no_soc_entity"
    unplugged = EvState(None)
    runner, _ = _run(monkeypatch, None, state=unplugged)
    rec = runner.ev_input_days[NOW.date().isoformat()]
    assert rec["plugged_in"]["value"] is None
    assert rec["plugged_in"]["reason"] == "plug_state_unknown"
    assert rec["available_min"]["reason"] == "state_unknown"


def test_night_ev_plan_unchanged_with_recording(monkeypatch):
    """The recording hook adds no load and changes no EV plan field (night fixture)."""
    night = datetime(2027, 1, 5, 2, 7, tzinfo=ZoneInfo("Europe/Amsterdam"))
    monkeypatch.setattr(ems_runner, "ev_options", lambda c: SOC_OPTS)
    monkeypatch.setattr(ems_runner, "read_ev_state", lambda *a: STATE)
    coordinator = SimpleNamespace(
        data={"outage": {"state": "normal"}}, ev_charge_now=False, hass=None
    )
    runner = ems_runner.ShadowRunner()
    monkeypatch.setattr(runner, "_record_ev_inputs", lambda *a, **k: None)
    plain = runner._with_ev(coordinator, night, _Inp(_P()))
    recorded_runner = ems_runner.ShadowRunner()
    recorded = recorded_runner._with_ev(coordinator, night, _Inp(_P()))
    assert recorded.problem.loads == plain.problem.loads
    assert recorded_runner._ev_spec == runner._ev_spec
    assert recorded_runner.ev_reason == runner.ev_reason


def test_keep_recent_drops_oldest_days():
    days = {f"2027-01-{d:02d}": {} for d in range(1, 12)}
    keep_recent(days, NOW.date())
    assert len(days) == KEEP_DAYS and "2027-01-01" not in days


async def test_diagnostics_publishes_ev_plan_inputs(
    hass: HomeAssistant, setup_integration: MockConfigEntry, monkeypatch
) -> None:
    coordinator = setup_integration.runtime_data
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["ev_plan_inputs"]["days_recorded"] == 0
    assert payload["ev_plan_inputs"]["days"] == []
    runner, _ = _run(monkeypatch, _sessions(10.0))
    coordinator.ems_shadow.ev_input_days = runner.ev_input_days
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["ev_plan_inputs"]
    assert block["days_recorded"] == 1
    day = block["days"][0]
    assert day["day"] == NOW.date().isoformat()
    assert day["audi_soc_pct"]["value"] == 40.0
    assert day["learned_avg_kwh"]["source"] == "ev_sessions"
