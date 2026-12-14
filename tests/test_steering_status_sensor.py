"""Steering status sensor (#1119): state, attributes, languages, diagnostics."""

from __future__ import annotations

import importlib
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import steering_status as ss
from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.status import (
    SteeringFacts,
    steering_blockers,
)
from custom_components.alpha_ems_manager.ems_runner import BLOCKED_UNCONFIRMED_TARIFFS
from custom_components.alpha_ems_manager.sensor import async_load_steering_texts

sb = importlib.import_module(
    "custom_components.alpha_ems_manager.ems.status.steering_blockers"
)
ENTITY = "sensor.alpha_ems_steering_status"
TRANSLATIONS = (
    Path(__file__).parents[1] / "custom_components/alpha_ems_manager/translations"
)

OPEN = SteeringFacts(
    mode="active",
    execution_enabled=True,
    dry_run=False,
    lp_plan_exists=True,
    battery_owner_automatic=True,
    battery_action_executable=True,
    ev_control_enabled=True,
    ev_owner_automatic=True,
    boiler_control_enabled=True,
    airco_control_enabled=True,
    outage_shadow_export_present=True,
    outage_simulation_approved=True,
)


def _release_all(monkeypatch) -> None:
    for name in (
        "CONTROL_EXECUTION_AVAILABLE",
        "EV_CONTROL_EXECUTION_AVAILABLE",
        "BOILER_CONTROL_EXECUTION_AVAILABLE",
        "AIRCO_CONTROL_EXECUTION_AVAILABLE",
    ):
        monkeypatch.setattr(sb, name, True)


def _all_blockers(monkeypatch):
    """Every blocker the model can produce: all gates closed, all facts worst."""
    for name in (
        "CONTROL_EXECUTION_AVAILABLE",
        "EV_CONTROL_EXECUTION_AVAILABLE",
        "BOILER_CONTROL_EXECUTION_AVAILABLE",
        "AIRCO_CONTROL_EXECUTION_AVAILABLE",
    ):
        monkeypatch.setattr(sb, name, False)
    worst = SteeringFacts(
        outage_shadow_forced=True, outage_shadow_days=3, outage_required_days=7
    )
    # The tariff block replaces ``battery.not_planned``, so cover both facts.
    return (
        steering_blockers(worst)
        + steering_blockers(replace(worst, blocked_unconfirmed_tariffs=True))
        + steering_blockers(replace(worst, lp_recovering=True))
    )


def _load(language: str) -> dict[str, str]:
    data = json.loads((TRANSLATIONS / f"{language}.json").read_text("utf-8"))
    return {
        key: value["message"]
        for key, value in data["exceptions"].items()
        if key.startswith(ss.TEXT_PREFIX)
    }


def test_state_options_cover_every_code_the_model_can_produce(monkeypatch) -> None:
    codes = {b.code for b in _all_blockers(monkeypatch)}
    assert codes == set(ss.ALL_CODES)


@pytest.mark.parametrize("language", ["en", "nl"])
def test_every_blocker_has_a_reason_and_step_text(monkeypatch, language) -> None:
    texts = _load(language)
    entity = json.loads((TRANSLATIONS / f"{language}.json").read_text("utf-8"))[
        "entity"
    ]["sensor"]["steering_status"]
    assert set(entity["state"]) == set(ss.STATE_OPTIONS)
    for blocker in _all_blockers(monkeypatch):
        assert texts[ss.text_key(blocker.reason_key)].strip()
        assert texts[ss.text_key(blocker.step_key)].strip()


def _tariff_block_coordinator(reason):
    return SimpleNamespace(
        ems_live=SimpleNamespace(blocked_reason=reason),
        lp_plan_view=lambda: None,
    )


def test_unconfirmed_tariff_block_is_the_primary_state(monkeypatch) -> None:
    """Regression: beta.62 showed ``battery_not_planned`` for this situation."""
    _release_all(monkeypatch)
    blocked = _tariff_block_coordinator(BLOCKED_UNCONFIRMED_TARIFFS)
    assert ss.build_facts(blocked).blocked_unconfirmed_tariffs is True
    report = ss.status_report(blocked, _load("en"))
    assert report["state"] == "battery.tariffs_unconfirmed"
    assert ss.state_for(steering_blockers(ss.build_facts(blocked))) == (
        "battery.tariffs_unconfirmed"
    )
    assert "battery.not_planned" not in [b["code"] for b in report["blockers"]]


def test_no_block_and_no_plan_still_reports_not_planned(monkeypatch) -> None:
    _release_all(monkeypatch)
    for reason in (None, "something_else"):
        coordinator = _tariff_block_coordinator(reason)
        assert ss.build_facts(coordinator).blocked_unconfirmed_tariffs is False
        report = ss.status_report(coordinator, _load("en"))
        assert report["blockers"][0]["code"] == "battery.not_planned"


def test_recovering_fallback_reports_recovering_not_no_plan(monkeypatch) -> None:
    _release_all(monkeypatch)
    live = SimpleNamespace(
        blocked_reason=None, own_mode_active=True, reason="lp_recovering"
    )
    coordinator = SimpleNamespace(ems_live=live, lp_plan_view=lambda: None)
    assert ss.build_facts(coordinator).lp_recovering is True
    report = ss.status_report(coordinator, _load("en"))
    codes_ = [b["code"] for b in report["blockers"]]
    assert "battery.recovering" in codes_
    assert "battery.not_planned" not in codes_
    # Another fallback reason is not a recovery.
    live.reason = "lp_missing"
    assert ss.build_facts(coordinator).lp_recovering is False


def test_gate_pending_keeps_the_recovering_blocker_for_all_components(
    monkeypatch,
) -> None:
    _release_all(monkeypatch)
    live = SimpleNamespace(
        blocked_reason=None, own_mode_active=True, reason="lp_gate_pending"
    )
    coordinator = SimpleNamespace(ems_live=live, lp_plan_view=lambda: None)
    assert ss.build_facts(coordinator).lp_recovering is True
    report = ss.status_report(coordinator, _load("en"))
    codes_ = [b["code"] for b in report["blockers"]]
    for component in ("battery", "ev", "boiler", "airco"):
        assert f"{component}.recovering" in codes_, component
    assert "battery.not_planned" not in codes_


def test_nl_and_en_texts_differ() -> None:
    en, nl = _load("en"), _load("nl")
    assert set(en) == set(nl)
    assert all(en[k] != nl[k] for k in en)


def test_all_gates_open_reports_steering(monkeypatch) -> None:
    _release_all(monkeypatch)
    monkeypatch.setattr(ss, "build_facts", lambda c: OPEN)
    report = ss.status_report(SimpleNamespace())
    assert report == {"state": "steering", "blockers": []}


def test_blockers_are_listed_primary_first(monkeypatch) -> None:
    _release_all(monkeypatch)
    facts = SteeringFacts(
        **{**OPEN.__dict__, "mode": "off", "ev_control_enabled": False}
    )
    monkeypatch.setattr(ss, "build_facts", lambda c: facts)
    report = ss.status_report(SimpleNamespace(), _load("en"))
    codes = [b["code"] for b in report["blockers"]]
    assert codes == [
        "battery.mode_not_active",
        "ev.mode_not_active",
        "ev.control_disabled",
    ]
    assert report["state"] == codes[0]
    first = report["blockers"][0]
    assert "Control Mode" in first["reason"]
    assert "Live" in first["step"]


@pytest.mark.parametrize("language", ["en", "nl"])
def test_status_reports_the_shadow_period_progress(monkeypatch, language) -> None:
    _release_all(monkeypatch)
    facts = SteeringFacts(
        **{**OPEN.__dict__, "outage_shadow_days": 3, "outage_required_days": 7}
    )
    monkeypatch.setattr(ss, "build_facts", lambda c: facts)
    report = ss.status_report(SimpleNamespace(), _load(language))
    item = report["blockers"][0]
    assert item["code"] == "outage.shadow_period"
    assert "3" in item["reason"] and "7" in item["reason"]
    assert "{" not in item["reason"]
    if language == "en":
        assert "day 3 of 7" in item["reason"]


@pytest.mark.parametrize("coordinator", [None, object(), SimpleNamespace(data=None)])
def test_never_raises_without_data(coordinator) -> None:
    report = ss.status_report(coordinator)
    assert report["blockers"]
    assert report["state"] == report["blockers"][0]["code"]


async def test_sensor_with_default_options_reports_mode_blocker(
    hass: HomeAssistant, setup_integration: MockConfigEntry, monkeypatch
) -> None:
    coordinator = setup_integration.runtime_data
    # A plan exists, so the deepest remaining cause is the Control Mode.
    monkeypatch.setattr(sb, "CONTROL_EXECUTION_AVAILABLE", True)
    real = ss.build_facts
    monkeypatch.setattr(
        ss, "build_facts", lambda c: replace(real(c), lp_plan_exists=True)
    )
    for language, needle in (("en", "Live"), ("nl", "Live")):
        hass.config.language = language
        await async_load_steering_texts(hass)
        coordinator.async_update_listeners()
        await hass.async_block_till_done()
        state = hass.states.get(ENTITY)
        assert state.state == "battery_mode_not_active"
        assert state.attributes["blocker_count"] == len(state.attributes["blockers"])
        assert state.attributes["blockers"][0]["code"] == "battery.mode_not_active"
        assert needle in state.attributes["next_step"]
        expected = _load(language)["steering_status_blocker_battery_mode_not_active"]
        assert state.attributes["reason"] == expected


async def test_diagnostics_include_the_steering_block(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["steering"]
    assert block["state"] == block["blockers"][0]["code"]
    assert {"code", "component", "reason", "step"} <= set(block["blockers"][0])
