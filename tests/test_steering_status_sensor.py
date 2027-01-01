"""Steering status sensor (#1119): state, attributes, languages, diagnostics."""

from __future__ import annotations

import importlib
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import steering_status as ss
from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.execution.actuator import WriteResult
from custom_components.alpha_ems_manager.ems.execution.ledger import ActuatorLedger
from custom_components.alpha_ems_manager.ems.status import (
    SteeringFacts,
    steering_blockers,
)
from custom_components.alpha_ems_manager.ems.status.device_blockers import (
    device_codes,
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
    for name in ("CONTROL_EXECUTION_AVAILABLE",):
        monkeypatch.setattr(sb, name, True)


def _all_blockers(monkeypatch):
    """Every blocker the model can produce: all gates closed, all facts worst."""
    for name in ("CONTROL_EXECUTION_AVAILABLE",):
        monkeypatch.setattr(sb, name, False)
    worst = SteeringFacts(
        outage_shadow_forced=True, outage_shadow_days=3, outage_required_days=7
    )
    # The tariff block replaces ``battery.not_planned``, so cover both facts.
    return (
        steering_blockers(worst)
        + steering_blockers(replace(worst, blocked_unconfirmed_tariffs=True))
        + steering_blockers(replace(worst, lp_recovering=True))
        + steering_blockers(replace(worst, lp_recovery_timed_out=True))
        + steering_blockers(replace(worst, lp_recovering=True, lp_startup_check=True))
        + steering_blockers(replace(worst, battery_start_refusal="sign_mismatch"))
        + steering_blockers(replace(worst, battery_start_refusal="deadman_not_short"))
    )


def _load(language: str) -> dict[str, str]:
    data = json.loads((TRANSLATIONS / f"{language}.json").read_text("utf-8"))
    return {
        key: value["message"]
        for key, value in data["exceptions"].items()
        if key.startswith(ss.TEXT_PREFIX)
    }


def test_state_options_cover_every_code_the_model_can_produce(monkeypatch) -> None:
    codes = {b.code for b in _all_blockers(monkeypatch)} | set(device_codes())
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
    for code in device_codes():
        component, name = code.split(".", 1)
        assert texts[f"steering_status_blocker_{component}_{name}"].strip()
        assert texts[f"steering_status_step_{component}_{name}"].strip()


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


def test_startup_check_state_and_texts_exist_in_both_languages() -> None:
    assert "battery_startup_check" in ss.STATE_OPTIONS
    for language in ("en", "nl"):
        texts = _load(language)
        assert texts["steering_status_blocker_battery_startup_check"]
        assert texts["steering_status_step_battery_startup_check"]


def test_nl_and_en_texts_differ() -> None:
    en, nl = _load("en"), _load("nl")
    assert set(en) == set(nl)
    assert all(en[k] != nl[k] for k in en)


def test_all_gates_open_reports_steering(monkeypatch) -> None:
    _release_all(monkeypatch)
    monkeypatch.setattr(ss, "build_facts", lambda c: OPEN)
    report = ss.status_report(SimpleNamespace())
    assert (report["state"], report["blockers"]) == ("steering", [])
    assert report["informational"] == []


def test_blockers_are_listed_primary_first(monkeypatch) -> None:
    _release_all(monkeypatch)
    facts = SteeringFacts(
        **{**OPEN.__dict__, "mode": "off", "ev_control_enabled": False}
    )
    monkeypatch.setattr(ss, "build_facts", lambda c: facts)
    report = ss.status_report(SimpleNamespace(), _load("en"))
    codes = [b["code"] for b in report["blockers"]]
    assert codes == ["battery.mode_not_active", "ev.mode_not_active"]
    assert [b["code"] for b in report["informational"]] == ["ev.control_disabled"]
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
    assert report["blockers"] == []
    assert report["state"] == "steering"
    item = report["informational"][0]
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


# -- per-device attributes (#1769) ---------------------------------------------

_WHEN = datetime(2027, 1, 5, 10, 0, tzinfo=UTC)
_DEVICE_KEYS = {
    "blocker_code",
    "blocker_text",
    "next_step",
    "last_write",
    "last_verified",
    "mode",
    "permit",
}


_REAL_EXECUTABLE_ACTION = ss._executable_action


_REAL_EXECUTABLE_ACTION = ss._executable_action


@pytest.fixture(autouse=True)
def _executable_step(monkeypatch):
    """The economic action needs a live coordinator; the facts only need a flag."""
    monkeypatch.setattr(ss, "_executable_action", lambda c: True)


def _device_coordinator(*, mode="active", written=True, ledger=None, **flags):
    result = SimpleNamespace(status="written", detail=None)
    stamp = _WHEN if written else None
    runner = SimpleNamespace(
        ev_write=SimpleNamespace(written_at=stamp, last_result=result),
        boiler_write=SimpleNamespace(last_written_at=stamp, last_result=result),
        airco_units={
            "synthetic-airco-a": SimpleNamespace(
                last_written_at=stamp, last_result=result
            ),
            "synthetic-airco-b": SimpleNamespace(
                last_written_at=None,
                last_result=SimpleNamespace(status="skipped", detail="verify_failed"),
            ),
        },
    )
    options = {
        "ev_control_enabled": True,
        "ev_control_stage": "live",
        "permit_boiler": True,
        "airco_control_enabled": True,
        "airco_devices": ["synthetic-airco-a", "synthetic-airco-b"],
        "permit_pv_curtail": True,
        **flags,
    }
    return SimpleNamespace(
        control_mode=mode,
        entry=SimpleNamespace(data={}, options=options),
        config=SimpleNamespace(control_execution_enabled=True, dry_run=False),
        battery_owner=SimpleNamespace(state="automatic"),
        lp_plan_view=lambda: object(),
        ems_live=SimpleNamespace(own_mode_active=False, reason=None),
        ems_shadow=runner,
        _last_control_write=stamp,
        actuator_ledger=ledger,
    )


def test_devices_cover_all_five_kinds_with_the_seven_attributes() -> None:
    devices = ss.status_report(_device_coordinator())["devices"]
    assert list(devices) == ["battery", "ev", "boiler", "airco_1", "airco_2", "pv"]
    for key, entry in devices.items():
        assert set(entry) - _DEVICE_KEYS == (
            {"ownership"} if key == "boiler" else set()
        )
        assert set(entry) >= _DEVICE_KEYS


def test_device_entries_keep_the_key_pin_boiler_adds_ownership() -> None:
    devices = ss.status_report(_device_coordinator())["devices"]
    for key, entry in devices.items():
        expected = _DEVICE_KEYS | {"ownership"} if key == "boiler" else _DEVICE_KEYS
        assert set(entry) == expected, key


@pytest.mark.parametrize("mode", ["off", "shadow", "trial", "bogus"])
def test_devices_never_report_none_outside_the_active_mode(mode) -> None:
    devices = ss.status_report(_device_coordinator(mode=mode))["devices"]
    for key, entry in devices.items():
        assert entry["blocker_code"] != "none", key
        assert entry["blocker_code"].split(".")[1] in {"mode_off", "mode_trial"}
        assert entry["mode"] == mode


def test_a_written_permitted_device_has_no_blocker_and_a_write_time() -> None:
    devices = ss.status_report(_device_coordinator())["devices"]
    assert devices["ev"]["blocker_code"] == "none"
    assert devices["ev"]["blocker_text"] == ""
    assert devices["ev"]["last_write"] == _WHEN.isoformat()
    assert devices["ev"]["permit"] is True
    assert devices["airco_1"]["blocker_code"] == "none"


def test_ev_shadow_gate_closed_reports_ev_shadow_in_en_and_nl() -> None:
    import json
    from pathlib import Path

    coord = _device_coordinator(ev_control_stage="shadow")
    ev = ss.status_report(coord)["devices"]["ev"]
    assert ev["blocker_code"] == "ev.shadow"
    assert "ev.shadow" in ss.ALL_CODES and "ev_shadow" in ss.STATE_OPTIONS
    base = Path(ss.__file__).parent / "translations"
    for lang in ("en", "nl"):
        data = json.loads((base / f"{lang}.json").read_text(encoding="utf-8"))
        texts = data["exceptions"]
        assert texts["steering_status_blocker_ev_shadow"]["message"]
        assert texts["steering_status_step_ev_shadow"]["message"]
    en = json.loads((base / "en.json").read_text(encoding="utf-8"))["exceptions"]
    nl = json.loads((base / "nl.json").read_text(encoding="utf-8"))["exceptions"]
    assert (
        en["steering_status_blocker_ev_shadow"]
        != nl["steering_status_blocker_ev_shadow"]
    )
    texts = {
        "steering_status_blocker_ev_shadow": "SHADOW TEXT",
    }
    shown = ss.status_report(coord, texts)["devices"]["ev"]
    assert shown["blocker_text"] == "SHADOW TEXT"


def test_permitted_active_and_not_written_has_exactly_one_blocker() -> None:
    devices = ss.status_report(_device_coordinator(written=False))["devices"]
    for key in ("battery", "ev", "boiler", "airco_1", "pv"):
        assert devices[key]["blocker_code"].endswith(".not_written"), key
        assert devices[key]["last_write"] is None
    assert devices["airco_2"]["blocker_code"] == "airco.verify_failed"


def test_each_airco_has_its_own_entry() -> None:
    devices = ss.status_report(_device_coordinator())["devices"]
    assert devices["airco_1"]["blocker_code"] == "none"
    assert devices["airco_2"]["blocker_code"] == "airco.verify_failed"
    assert devices["airco_2"]["last_write"] is None


def test_permit_off_is_not_permitted() -> None:
    coordinator = _device_coordinator(ev_control_enabled=False, permit_pv_curtail=False)
    devices = ss.status_report(coordinator)["devices"]
    assert devices["ev"]["blocker_code"] == "ev.not_permitted"
    assert devices["ev"]["permit"] is False
    assert devices["pv"]["blocker_code"] == "pv.not_permitted"


def test_last_verified_comes_from_the_actuator_ledger() -> None:
    ledger = ActuatorLedger()
    ledger.record("ev", WriteResult("verified", None, True, True))
    ledger.record("boiler", WriteResult("error", "apply_failed", True, False))
    devices = ss.status_report(_device_coordinator(ledger=ledger))["devices"]
    assert devices["ev"]["last_verified"] == _WHEN.isoformat()
    assert devices["boiler"]["last_verified"] is None


def test_devices_use_the_translated_texts() -> None:
    devices = ss.status_report(_device_coordinator(mode="off"), _load("nl"))["devices"]
    assert "stuurmodus" in devices["ev"]["blocker_text"].lower()
    assert devices["ev"]["next_step"]


def test_devices_never_raise_without_data() -> None:
    assert ss.device_report(SimpleNamespace()) is not None


async def test_diagnostics_steering_block_has_the_devices_map(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    devices = payload["steering"]["devices"]
    assert {"battery", "ev", "boiler", "airco_1", "pv"} <= set(devices)
    for key, entry in devices.items():
        assert set(entry) - _DEVICE_KEYS == (
            {"ownership"} if key == "boiler" else set()
        )
        assert entry["mode"] != "active"
        assert entry["blocker_code"] != "none"


async def test_sensor_attribute_carries_the_devices_map(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    state = hass.states.get(ENTITY)
    assert state is not None
    assert {"battery", "ev", "boiler", "airco_1", "pv"} <= set(
        state.attributes["devices"]
    )


def test_permit_ev_false_beats_legacy_true_in_the_status() -> None:
    devices = ss.status_report(_device_coordinator(permit_ev=False))["devices"]
    assert devices["ev"]["permit"] is False
    assert devices["ev"]["blocker_code"] == "ev.not_permitted"


def test_status_permit_matches_the_write_path_for_the_same_options() -> None:
    from custom_components.alpha_ems_manager.ev_adapter import ev_permit

    for flags in (
        {"ev_control_enabled": True},
        {"ev_control_enabled": False},
        {"permit_ev": True, "ev_control_enabled": False},
        {"permit_ev": False, "ev_control_enabled": True},
        {"permit_ev": True},
    ):
        coordinator = _device_coordinator(**flags)
        devices = ss.status_report(coordinator)["devices"]
        assert devices["ev"]["permit"] is ev_permit(coordinator.entry.options), flags


# -- refused start (#4807) ---------------------------------------------------

_NOW = datetime(2026, 12, 28, 18, 7, tzinfo=UTC)


def _refusal_coordinator(events, row_action="export"):
    base = _device_coordinator()
    base._control_events = events
    base._row_action = row_action
    return base


def _refusal_event(at, reason="deadman_not_short", branch="start"):
    return {
        "at": at.isoformat(),
        "state": reason,
        "inhibit_reason": None,
        "refusal": reason,
        "branch": branch,
    }


@pytest.fixture
def refusal_env(monkeypatch):
    """Frozen clock; economic action idle (as during a refusal); row from the stub."""
    monkeypatch.setattr(ss, "_executable_action", lambda c: False)
    monkeypatch.setattr(ss.dt_util, "utcnow", lambda: _NOW)
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.sensor._lp_current_row_action",
        lambda c: c._row_action,
    )


def _battery_codes(coordinator):
    return [
        b.code
        for b in steering_blockers(ss.build_facts(coordinator))
        if b.component == "battery"
    ]


def test_ac1_refused_start_in_the_open_quarter_names_the_refusal(refusal_env) -> None:
    coordinator = _refusal_coordinator([_refusal_event(_NOW.replace(minute=2))])
    facts = ss.build_facts(coordinator)
    assert facts.battery_start_refusal == "deadman_not_short"
    codes = _battery_codes(coordinator)
    assert "battery.start_refused" in codes
    assert "battery.action_not_executable" not in codes
    report = ss.status_report(coordinator, _load("en"))
    texts = {b["code"]: b for b in report["blockers"]}
    assert "dead-man" in texts["battery.start_refused"]["reason"]
    assert "battery.action_not_executable" not in texts
    assert "no battery command" not in str(report["blockers"])
    assert (
        "refus" in texts["battery.start_refused"]["step"]
        or "start" in (texts["battery.start_refused"]["step"])
    )


def test_ac1_other_reason_uses_the_generic_text(refusal_env) -> None:
    coordinator = _refusal_coordinator(
        [_refusal_event(_NOW.replace(minute=2), "sign_mismatch")]
    )
    blocker = next(
        b
        for b in steering_blockers(ss.build_facts(coordinator))
        if b.code == "battery.start_refused"
    )
    assert dict(blocker.params) == {"refusal": "sign_mismatch"}
    assert blocker.reason_key.endswith("start_refused")


def test_ac2_refusal_from_an_earlier_quarter_keeps_the_normal_text(
    refusal_env,
) -> None:
    coordinator = _refusal_coordinator(
        [_refusal_event(_NOW.replace(minute=59, hour=17))]
    )
    assert ss.build_facts(coordinator).battery_start_refusal is None
    codes = _battery_codes(coordinator)
    assert "battery.action_not_executable" in codes
    assert "battery.start_refused" not in codes


def test_only_the_newest_start_branch_event_counts(refusal_env) -> None:
    old = _refusal_event(_NOW.replace(minute=1), "sign_mismatch")
    newer_other_branch = _refusal_event(_NOW.replace(minute=5), "x", branch="advisory")
    newest_start = _refusal_event(_NOW.replace(minute=6), "deadman_not_short")
    coordinator = _refusal_coordinator([newer_other_branch, newest_start, old])
    assert ss.build_facts(coordinator).battery_start_refusal == "deadman_not_short"
    # The newest start event is from an earlier quarter: the older in-quarter
    # refusal behind it must not resurface.
    stale = _refusal_event(_NOW.replace(hour=17, minute=50))
    coordinator = _refusal_coordinator([stale, old])
    assert ss.build_facts(coordinator).battery_start_refusal is None


@pytest.mark.parametrize("row_action", ["idle", "hold"])
def test_ac3_no_executable_row_keeps_the_no_command_blocker(
    refusal_env, row_action
) -> None:
    coordinator = _refusal_coordinator(
        [_refusal_event(_NOW.replace(minute=2))], row_action=row_action
    )
    assert ss.build_facts(coordinator).battery_start_refusal is None
    codes = _battery_codes(coordinator)
    assert "battery.action_not_executable" in codes
    assert "battery.start_refused" not in codes


def test_refusal_does_not_show_while_the_action_is_executable(
    refusal_env, monkeypatch
) -> None:
    monkeypatch.setattr(ss, "_executable_action", lambda c: True)
    coordinator = _refusal_coordinator([_refusal_event(_NOW.replace(minute=2))])
    codes = _battery_codes(coordinator)
    assert "battery.start_refused" not in codes
    assert "battery.action_not_executable" not in codes


@pytest.mark.parametrize("language", ["en", "nl"])
def test_ac4_start_refused_texts_exist_in_both_languages(language) -> None:
    texts = _load(language)
    for key in (
        "steering_status_blocker_battery_start_refused",
        "steering_status_blocker_battery_start_refused_deadman",
        "steering_status_step_battery_start_refused",
    ):
        assert texts[key].strip()
    assert "{refusal}" in texts["steering_status_blocker_battery_start_refused"]
    data = json.loads((TRANSLATIONS / f"{language}.json").read_text("utf-8"))
    states = data["entity"]["sensor"]["steering_status"]["state"]
    assert states["battery_start_refused"].strip()
    assert "battery_start_refused" in ss.STATE_OPTIONS


_QUIET = {**OPEN.__dict__, "battery_action_executable": False}


@pytest.mark.parametrize("language", ["en", "nl"])
def test_quiet_plan_with_every_device_off_shows_info_only(
    monkeypatch, language
) -> None:
    """AC-1/AC-4/AC-5: the false blockers of an idle plan are informational."""
    _release_all(monkeypatch)
    facts = SteeringFacts(
        **{
            **_QUIET,
            "ev_control_enabled": False,
            "boiler_control_enabled": False,
            "airco_control_enabled": False,
            "outage_shadow_export_present": False,
            "outage_simulation_approved": False,
            "outage_shadow_forced": True,
            "outage_shadow_days": 1,
            "outage_required_days": 7,
        }
    )
    monkeypatch.setattr(ss, "build_facts", lambda c: facts)
    report = ss.status_report(SimpleNamespace(), _load(language))
    assert (report["state"], report["blockers"]) == ("steering", [])
    codes = {b["code"] for b in report["informational"]}
    assert {
        "battery.action_not_executable",
        "ev.control_disabled",
        "boiler.control_disabled",
        "airco.control_disabled",
        "outage.no_shadow_export",
        "outage.simulation_not_approved",
        "outage.shadow_forced",
        "outage.shadow_period",
    } <= codes
    for item in report["informational"]:
        assert item["reason"].strip() and item["step"].strip()
        assert not item["reason"].startswith("steering.")
        assert not item["step"].startswith("steering.")


def test_idle_plan_with_execution_disabled_has_one_blocker(monkeypatch) -> None:
    """AC-2."""
    _release_all(monkeypatch)
    facts = SteeringFacts(**{**_QUIET, "execution_enabled": False})
    monkeypatch.setattr(ss, "build_facts", lambda c: facts)
    report = ss.status_report(SimpleNamespace())
    assert [b["code"] for b in report["blockers"]] == ["battery.execution_not_enabled"]
    assert report["state"] == "battery.execution_not_enabled"


async def test_sensor_attributes_count_only_blocking_items(monkeypatch) -> None:
    """AC-1/AC-4 through the real sensor attribute function."""
    from custom_components.alpha_ems_manager.sensor import _steering_attributes

    _release_all(monkeypatch)
    facts = SteeringFacts(**{**_QUIET, "ev_control_enabled": False})
    monkeypatch.setattr(ss, "build_facts", lambda c: facts)
    attrs = _steering_attributes(SimpleNamespace())
    assert attrs["blocker_count"] == 0
    assert attrs["blockers"] == []
    assert attrs["reason"] is None and attrs["next_step"] is None
    assert {i["code"] for i in attrs["informational"]} == {
        "battery.action_not_executable",
        "ev.control_disabled",
    }


@pytest.mark.parametrize("state", ["prepared", "running", "idle"])
def test_executable_action_follows_a_live_execution(monkeypatch, state):
    from custom_components.alpha_ems_manager import sensor as sensor_module

    monkeypatch.setattr(sensor_module, "_economic_action_value", lambda _c: "hold")
    report = {
        "state": state,
        "quarter": {
            "intent": "grid_charge",
            "quarter_start": datetime(2026, 12, 30, 15, 45, tzinfo=UTC).isoformat(),
        },
        "power": {"applied_kw": -9.5},
    }
    coordinator = SimpleNamespace(data={"control": {"execution": report}})
    assert _REAL_EXECUTABLE_ACTION(coordinator) is (state != "idle")


# -- frozen below_reserve hold (#5565) ---------------------------------------


@pytest.fixture
def below_reserve_env(monkeypatch):
    """Real ``_executable_action``: LP charge row, frozen hold/below_reserve."""
    from custom_components.alpha_ems_manager import sensor as sensor_module
    from custom_components.alpha_ems_manager.ems.execution.decision import (
        QuarterDecision,
    )

    row = SimpleNamespace(action="charge", battery_kwh=0.2, grid_export_caused_kwh=0.0)
    decision = QuarterDecision(_NOW, "hold", 0.0, "below_reserve", None, 1.0, None)
    monkeypatch.setattr(ss, "_executable_action", _REAL_EXECUTABLE_ACTION)
    monkeypatch.setattr(ss.dt_util, "utcnow", lambda: _NOW)
    monkeypatch.setattr(sensor_module, "_lp_current_row", lambda *_: row)
    monkeypatch.setattr(sensor_module, "_lp_not_steering", lambda _c: False)
    monkeypatch.setattr(sensor_module, "_blocked_reason", lambda _c: None)
    monkeypatch.setattr(sensor_module, "_live_target", lambda _c: None)
    monkeypatch.setattr(sensor_module, "_modelled_current_action", lambda _c: None)
    monkeypatch.setattr(sensor_module, "_executing_view", lambda _c: {"owned": False})
    monkeypatch.setattr(sensor_module, "_self_consume_power_kw", lambda _c: None)

    def build(events):
        coordinator = _refusal_coordinator(events, row_action="charge")
        coordinator.lp_plan_view = lambda: object()
        coordinator.current_quarter_decision = lambda: decision
        coordinator.display_plan_view = lambda: None
        coordinator.economic_blocked_reason = "execution_unavailable"
        coordinator.battery_held_at_floor = lambda: False
        return coordinator

    return build


def test_below_reserve_hold_suggests_no_start_command(below_reserve_env) -> None:
    coordinator = below_reserve_env([])
    assert ss._executable_action(coordinator) is False
    assert ss.build_facts(coordinator).battery_start_refusal is None
    codes = _battery_codes(coordinator)
    assert "battery.action_not_executable" in codes
    assert "battery.start_refused" not in codes


def test_below_reserve_hold_with_a_refusal_event_keeps_start_refused(
    below_reserve_env,
) -> None:
    coordinator = below_reserve_env([_refusal_event(_NOW.replace(minute=2))])
    assert ss._executable_action(coordinator) is False
    assert ss.build_facts(coordinator).battery_start_refusal == "deadman_not_short"
    codes = _battery_codes(coordinator)
    assert "battery.start_refused" in codes
    assert "battery.action_not_executable" not in codes
