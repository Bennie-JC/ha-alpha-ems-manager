"""Steering blockers: one test per code, ordering, open snapshot, purity."""

from __future__ import annotations

import ast
import importlib
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.ems.status import (
    Blocker,
    SteeringFacts,
    primary,
    steering_blockers,
)

sb = importlib.import_module(
    "custom_components.alpha_ems_manager.ems.status.steering_blockers"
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


@pytest.fixture
def released(monkeypatch):
    """Pretend every release-gate constant is open."""
    for name in ("CONTROL_EXECUTION_AVAILABLE",):
        monkeypatch.setattr(sb, name, True)


def codes(facts):
    return [b.code for b in steering_blockers(facts)]


def test_fully_open_returns_nothing(released):
    assert steering_blockers(OPEN) == ()
    assert primary(()) is None


def test_tariff_block_comes_first_and_replaces_not_planned(released):
    got = codes(replace(OPEN, lp_plan_exists=False, blocked_unconfirmed_tariffs=True))
    assert got[0] == "battery.tariffs_unconfirmed"
    assert "battery.not_planned" not in got
    assert "battery.tariffs_unconfirmed" not in codes(
        replace(OPEN, lp_plan_exists=False)
    )


@pytest.mark.parametrize("component", ["battery", "ev", "boiler", "airco"])
def test_recovering_replaces_not_planned(released, component):
    got = codes(replace(OPEN, lp_plan_exists=False, lp_recovering=True))
    assert f"{component}.recovering" in got
    assert f"{component}.not_planned" not in got


def test_startup_check_replaces_recovering_for_the_battery_only(released):
    facts = replace(
        OPEN, lp_plan_exists=False, lp_recovering=True, lp_startup_check=True
    )
    got = codes(facts)
    assert "battery.startup_check" in got
    assert "battery.recovering" not in got
    for component in ("ev", "boiler", "airco"):
        assert f"{component}.recovering" in got
    assert steering_blockers(facts)[0].code == "battery.startup_check"


def test_recovering_never_hides_the_tariff_block(released):
    got = codes(
        replace(
            OPEN,
            lp_plan_exists=False,
            lp_recovering=True,
            blocked_unconfirmed_tariffs=True,
        )
    )
    assert "battery.tariffs_unconfirmed" in got
    assert "battery.recovering" not in got


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"lp_plan_exists": False}, "battery.not_planned"),
        ({"mode": "off"}, "battery.mode_not_active"),
        ({"execution_enabled": False}, "battery.execution_not_enabled"),
        ({"dry_run": True}, "battery.dry_run"),
        ({"battery_owner_automatic": False}, "battery.owner_not_automatic"),
        ({"battery_action_executable": False}, "battery.action_not_executable"),
        (
            {
                "battery_action_executable": False,
                "battery_start_refusal": "zero_setpoint",
            },
            "battery.start_refused",
        ),
        ({"lp_plan_exists": False}, "ev.not_planned"),
        ({"mode": "off"}, "ev.mode_not_active"),
        ({"ev_control_enabled": False}, "ev.control_disabled"),
        ({"ev_owner_automatic": False}, "ev.owner_not_automatic"),
        ({"lp_plan_exists": False}, "boiler.not_planned"),
        ({"boiler_control_enabled": False}, "boiler.control_disabled"),
        ({"lp_plan_exists": False}, "airco.not_planned"),
        ({"airco_control_enabled": False}, "airco.control_disabled"),
        ({"outage_shadow_forced": True}, "outage.shadow_forced"),
        ({"outage_shadow_export_present": False}, "outage.no_shadow_export"),
        ({"outage_simulation_approved": False}, "outage.simulation_not_approved"),
        (
            {"outage_shadow_days": 3, "outage_required_days": 7},
            "outage.shadow_period",
        ),
    ],
)
def test_each_code_alone(released, change, code):
    assert code in codes(replace(OPEN, **change))


@pytest.mark.parametrize("component", ["battery"])
def test_release_gate_reported_whatever_the_options(monkeypatch, component):
    monkeypatch.setattr(sb, "CONTROL_EXECUTION_AVAILABLE", False)
    found = [
        b
        for b in steering_blockers(OPEN)
        if b.code == f"{component}.execution_unavailable"
    ]
    assert len(found) == 1
    assert found[0].step_key == sb.STEP_NOT_AVAILABLE


def test_release_gate_constant_is_read_not_copied():
    assert const.CONTROL_EXECUTION_AVAILABLE is sb.CONTROL_EXECUTION_AVAILABLE


def test_battery_order_deepest_first():
    facts = SteeringFacts()
    battery = [b.code for b in steering_blockers(facts) if b.component == "battery"]
    expected = [
        "battery.not_planned",
        "battery.execution_unavailable",
        "battery.mode_not_active",
        "battery.execution_not_enabled",
        "battery.dry_run",
        "battery.owner_not_automatic",
        "battery.action_not_executable",
    ]
    if const.CONTROL_EXECUTION_AVAILABLE:
        expected.remove("battery.execution_unavailable")
    assert battery == expected
    assert primary(steering_blockers(facts)).code == "battery.not_planned"


def test_ev_order_and_outage_order(released):
    facts = SteeringFacts()
    ev = [b.code for b in steering_blockers(facts) if b.component == "ev"]
    assert ev == [
        "ev.not_planned",
        "ev.mode_not_active",
        "ev.control_disabled",
        "ev.owner_not_automatic",
    ]
    outage = [
        b.code
        for b in steering_blockers(replace(facts, outage_shadow_forced=True))
        if b.component == "outage"
    ]
    assert outage == [
        "outage.shadow_forced",
        "outage.no_shadow_export",
        "outage.simulation_not_approved",
    ]


def test_shadow_period_blocker_carries_the_progress():
    facts = replace(OPEN, outage_shadow_days=3, outage_required_days=7)
    found = [b for b in steering_blockers(facts) if b.code == "outage.shadow_period"]
    assert [b.params for b in found] == [(("days", 3), ("required", 7))]


@pytest.mark.parametrize(("days", "required"), [(7, 7), (9, 7), (0, 0)])
def test_shadow_period_blocker_absent_when_complete_or_unknown(days, required):
    facts = replace(OPEN, outage_shadow_days=days, outage_required_days=required)
    assert "outage.shadow_period" not in codes(facts)


def test_components_are_grouped_in_fixed_order():
    seen = []
    for b in steering_blockers(SteeringFacts()):
        if not seen or seen[-1] != b.component:
            seen.append(b.component)
    assert seen == ["battery", "ev", "boiler", "airco", "outage"]


def test_blocker_shape():
    for b in steering_blockers(SteeringFacts()):
        assert isinstance(b, Blocker)
        assert b.component in sb.COMPONENTS
        assert b.reason_key.startswith("steering.blocker.")
        assert b.step_key.startswith("steering.step.")


def test_reused_refusal_codes_match_safety_constants():
    assert sb.BLOCKER_RELEASE_GATE == const.REFUSE_EXECUTION_UNAVAILABLE
    assert sb.BLOCKER_MODE_NOT_ACTIVE == const.REFUSE_MODE_NOT_ACTIVE
    assert sb.BLOCKER_EXECUTION_NOT_ENABLED == const.REFUSE_EXECUTION_NOT_ENABLED
    assert sb.BLOCKER_OWNER_NOT_AUTOMATIC == const.REFUSE_OWNER_NOT_AUTOMATIC


def test_module_is_pure_and_has_no_owned_comparison():
    path = Path(sb.__file__)
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert not any(a.name.startswith("homeassistant") for a in node.names)
        if isinstance(node, ast.ImportFrom):
            assert not (node.module or "").startswith("homeassistant")
        if isinstance(node, ast.Compare):
            assert "owned" not in ast.unparse(node)


def _frank_2027_assessment(profile):
    from datetime import date

    from custom_components.alpha_ems_manager.ems.tariffs import (
        TariffOptions,
        assess_tariffs,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.terms import Resolution

    day = date(2027, 3, 1)
    opts = TariffOptions(rules_from=date(2027, 1, 1), energy_tax_eur_kwh=0.12)
    return assess_tariffs(opts, Resolution(profile, False, ()), day)


def test_bundled_frank_2027_quarter_no_longer_blocks_trading(released):
    """#3396/#3397 confirmed the bundled Frank 2027 profile: no blocker."""
    from datetime import date

    from custom_components.alpha_ems_manager.ems.tariffs.registry import (
        load_bundled,
        profile_at,
    )

    profile = profile_at(load_bundled(), "frank-energie", "dynamic", date(2027, 3, 1))
    assessment = _frank_2027_assessment(profile)
    got = codes(replace(OPEN, blocked_unconfirmed_tariffs=not assessment.confirmed))
    assert "battery.tariffs_unconfirmed" not in got


def test_unconfirmed_2027_profile_blocks_trading(released):
    """A synthetic 2027 profile with purchase_markup missing keeps the blocker."""
    from dataclasses import replace as dc_replace
    from datetime import date

    from custom_components.alpha_ems_manager.ems.tariffs.registry import (
        load_bundled,
        profile_at,
    )

    profile = profile_at(load_bundled(), "frank-energie", "dynamic", date(2027, 3, 1))
    components = tuple(
        dc_replace(c, confirmed=False, status="missing", value=None)
        if c.kind == "purchase_markup"
        else c
        for c in profile.components
    )
    synthetic = dc_replace(profile, components=components)
    assessment = _frank_2027_assessment(synthetic)
    assert not assessment.confirmed
    got = codes(replace(OPEN, blocked_unconfirmed_tariffs=not assessment.confirmed))
    assert got[0] == "battery.tariffs_unconfirmed"


# -- per-device blocker (#1769) -------------------------------------------------

_devices = importlib.import_module(
    "custom_components.alpha_ems_manager.ems.status.device_blockers"
)
_LAST_CODES = (
    None,
    "verify_failed",
    "conflict",
    "cooldown",
    "foreign_dispatch",
    "capability_unknown",
    "capability_not_available",
)


def _device_cases(component):
    for mode in ("off", "shadow", "trial", "active"):
        for permit in (False, True):
            for owner in ("automatic", "external", "manual"):
                for plan in (False, True):
                    for recovering in (False, True):
                        for last in _LAST_CODES:
                            for written in (False, True):
                                yield _devices.DeviceFacts(
                                    component=component,
                                    mode=mode,
                                    permit=permit,
                                    owner=owner,
                                    lp_plan_exists=plan,
                                    lp_recovering=recovering,
                                    tariffs_confirmed=component != "battery"
                                    or not recovering,
                                    last_code=last,
                                    written=written,
                                )


@pytest.mark.parametrize("component", sorted(_devices.DEVICE_CODES))
def test_device_blocker_codes_stay_in_the_catalogue(component):
    seen = set()
    for facts in _device_cases(component):
        blocker = _devices.device_blocker(facts)
        if blocker is not None:
            assert blocker.component == component
            seen.add(blocker.code.split(".", 1)[1])
    assert seen <= set(_devices.DEVICE_CODES[component])
    assert {"mode_off", "mode_trial", "not_permitted", "not_written"} <= seen


@pytest.mark.parametrize("component", sorted(_devices.DEVICE_CODES))
def test_permitted_active_and_not_written_always_has_one_code(component):
    for facts in _device_cases(component):
        if facts.mode == "active" and facts.permit and not facts.written:
            blocker = _devices.device_blocker(facts)
            assert blocker is not None, facts


@pytest.mark.parametrize("component", sorted(_devices.DEVICE_CODES))
def test_off_and_trial_always_block_and_never_say_none(component):
    for facts in _device_cases(component):
        if facts.mode != "active":
            blocker = _devices.device_blocker(facts)
            assert blocker is not None
            assert blocker.code.split(".", 1)[1] in {"mode_off", "mode_trial"}


def test_ev_shadow_blocker_needs_a_closed_gate_and_a_permit(released):
    assert "ev.shadow" not in codes(OPEN)
    closed = replace(OPEN, ev_shadow_gate=True)
    assert "ev.shadow" in codes(closed)
    assert "ev.shadow" not in codes(replace(closed, ev_control_enabled=False))
    assert "boiler.shadow" not in codes(closed)


def test_ev_device_shadow_blocker_only_for_a_permitted_live_ev():
    base = _devices.DeviceFacts(
        component="ev", mode="active", permit=True, lp_plan_exists=True, written=True
    )
    shadow = replace(base, shadow_gate=True)
    assert _devices.device_blocker(shadow).code == "ev.shadow"
    assert _devices.device_blocker(replace(shadow, permit=False)).code == (
        "ev.not_permitted"
    )
    assert _devices.device_blocker(replace(shadow, mode="off")).code == "ev.mode_off"
    assert _devices.device_blocker(base) is None


def test_device_blocker_names_the_precedence_mode_permit_owner():
    base = _devices.DeviceFacts(
        component="ev", mode="active", permit=True, lp_plan_exists=True, written=True
    )
    assert _devices.device_blocker(base) is None
    assert (
        _devices.device_blocker(replace(base, owner="external")).code
        == "ev.foreign_dispatch"
    )
    assert (
        _devices.device_blocker(replace(base, owner="manual")).code
        == "ev.owner_not_automatic"
    )
    assert (
        _devices.device_blocker(replace(base, permit=False, owner="external")).code
        == "ev.not_permitted"
    )
    assert (
        _devices.device_blocker(replace(base, last_code="verify_failed")).code
        == "ev.verify_failed"
    )
    assert (
        _devices.device_blocker(replace(base, written=False, lp_recovering=True)).code
        == "ev.recovering"
    )


def test_device_codes_are_all_state_options():
    from custom_components.alpha_ems_manager import steering_status as ss

    assert set(_devices.device_codes()) <= set(ss.ALL_CODES)


def test_device_blocker_shows_recovery_timed_out_before_recovering():
    base = _devices.DeviceFacts(
        component="boiler", mode="active", permit=True, lp_plan_exists=True
    )
    both = replace(base, lp_recovering=True, lp_recovery_timed_out=True)
    assert _devices.device_blocker(both).code == "boiler.recovery_timed_out"
    assert (
        _devices.device_blocker(replace(base, lp_recovering=True)).code
        == "boiler.recovering"
    )


def test_timed_out_takes_precedence_over_recovering_in_the_model():
    facts = replace(OPEN, lp_recovering=True, lp_recovery_timed_out=True)
    found = codes(facts)
    for component in ("battery", "ev", "boiler", "airco"):
        assert f"{component}.recovery_timed_out" in found
        assert f"{component}.recovering" not in found


# -- boiler ownership (#3874) -------------------------------------------------

_NOW = datetime(2027, 1, 5, 10, 0, tzinfo=UTC)
_OWNERSHIP_KEYS = {"owner", "yield_until", "last_status", "last_reason"}


def _ownership_coordinator(yield_until=None, result=None, *, with_runner=True):
    from custom_components.alpha_ems_manager.ems.execution.ownership import (
        OwnershipState,
    )

    runner = SimpleNamespace(
        boiler_ownership=OwnershipState(yield_until=yield_until),
        boiler_write=SimpleNamespace(last_written_at=None, last_result=result),
        ev_write=None,
        airco_units={},
    )
    return SimpleNamespace(
        ems_shadow=runner if with_runner else None,
        entry=SimpleNamespace(data={}, options={"permit_boiler": True}),
        control_mode="active",
    )


@pytest.fixture
def frozen_now(monkeypatch):
    from custom_components.alpha_ems_manager import steering_status as ss

    monkeypatch.setattr(ss.dt_util, "utcnow", lambda: _NOW)
    return ss


def test_boiler_entry_has_ownership_keys(frozen_now):
    report = frozen_now.device_report(_ownership_coordinator())
    assert set(report["boiler"]["ownership"]) == _OWNERSHIP_KEYS
    assert all("ownership" not in v for k, v in report.items() if k != "boiler")


def test_boiler_ownership_ems_when_no_window(frozen_now):
    own = frozen_now.device_report(_ownership_coordinator())["boiler"]["ownership"]
    assert own["owner"] == "ems"
    assert own["yield_until"] is None


def test_boiler_ownership_external_during_window(frozen_now):
    until = _NOW + timedelta(hours=2)
    own = frozen_now.device_report(_ownership_coordinator(until))["boiler"]["ownership"]
    assert own["owner"] == "external"
    assert own["yield_until"] == until.isoformat()


def test_boiler_ownership_expired_window_is_ems(frozen_now):
    until = _NOW - timedelta(minutes=1)
    own = frozen_now.device_report(_ownership_coordinator(until))["boiler"]["ownership"]
    assert own["owner"] == "ems"


def test_boiler_ownership_reports_last_write_status(frozen_now):
    result = SimpleNamespace(status="skipped", detail="external_change")
    own = frozen_now.device_report(_ownership_coordinator(None, result))["boiler"][
        "ownership"
    ]
    assert (own["last_status"], own["last_reason"]) == ("skipped", "external_change")


def test_boiler_ownership_missing_runner_is_safe(frozen_now):
    own = frozen_now._boiler_ownership(SimpleNamespace())
    assert own == {
        "owner": "ems",
        "yield_until": None,
        "last_status": None,
        "last_reason": None,
    }
    assert frozen_now._boiler_ownership(None) == own
    assert (
        frozen_now._boiler_ownership(_ownership_coordinator(with_runner=False)) == own
    )


async def test_diagnostics_steering_boiler_has_ownership(hass, setup_integration):
    from custom_components.alpha_ems_manager.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    own = payload["steering"]["devices"]["boiler"]["ownership"]
    assert set(own) == _OWNERSHIP_KEYS


def test_start_refusal_replaces_the_no_command_blocker_only_when_set(released):
    refused = replace(
        OPEN, battery_action_executable=False, battery_start_refusal="sign_mismatch"
    )
    assert "battery.action_not_executable" not in codes(refused)
    assert "battery.start_refused" in codes(refused)
    plain = replace(OPEN, battery_action_executable=False)
    assert "battery.action_not_executable" in codes(plain)
    assert "battery.start_refused" not in codes(plain)
    # An executable action shows neither.
    executable = replace(OPEN, battery_start_refusal="sign_mismatch")
    assert codes(executable) == []


def test_deadman_refusal_gets_its_own_reason_text_key(released):
    facts = replace(
        OPEN, battery_action_executable=False, battery_start_refusal="deadman_not_short"
    )
    (blocker,) = [
        b for b in steering_blockers(facts) if b.code == "battery.start_refused"
    ]
    assert blocker.reason_key.endswith("start_refused_deadman")
    assert blocker.step_key.endswith("battery.start_refused")


INFO_CODES = {
    "battery.action_not_executable",
    "ev.control_disabled",
    "ev.shadow",
    "boiler.control_disabled",
    "airco.control_disabled",
    "outage.shadow_forced",
    "outage.no_shadow_export",
    "outage.simulation_not_approved",
    "outage.shadow_period",
}


def test_quiet_idle_plan_has_no_blocking_blocker(released):
    """AC-1; the old behaviour (every blocker counts) would fail this."""
    quiet = replace(OPEN, battery_action_executable=False)
    got = steering_blockers(quiet)
    assert [b.code for b in got] == ["battery.action_not_executable"]
    assert sb.blocking(got) == ()
    assert primary(got) is None
    assert [b.code for b in sb.informational(got)] == ["battery.action_not_executable"]


def test_idle_plan_with_execution_disabled_blocks_once(released):
    """AC-2."""
    got = steering_blockers(
        replace(OPEN, battery_action_executable=False, execution_enabled=False)
    )
    real = sb.blocking(got)
    assert [b.code for b in real] == ["battery.execution_not_enabled"]
    assert primary(got) is real[0]


@pytest.mark.parametrize("refusal", ["sign_mismatch", "deadman_not_short"])
def test_refused_start_stays_blocking(released, refusal):
    """AC-3."""
    got = steering_blockers(
        replace(OPEN, battery_action_executable=False, battery_start_refusal=refusal)
    )
    real = sb.blocking(got)
    assert [b.code for b in real] == ["battery.start_refused"]
    assert primary(got).code == "battery.start_refused"
    if refusal == "deadman_not_short":
        assert real[0].reason_key.endswith("_deadman")


def test_off_by_option_and_approval_items_are_informational(released):
    """AC-4: exactly the listed codes are info, each one tested."""
    facts = replace(
        OPEN,
        battery_action_executable=False,
        ev_control_enabled=False,
        boiler_control_enabled=False,
        airco_control_enabled=False,
        outage_shadow_forced=True,
        outage_shadow_export_present=False,
        outage_simulation_approved=False,
        outage_shadow_days=1,
        outage_required_days=7,
    )
    got = steering_blockers(facts)
    assert {b.code for b in sb.informational(got)} == INFO_CODES - {"ev.shadow"}
    assert sb.blocking(got) == ()
    shadow = steering_blockers(replace(OPEN, ev_shadow_gate=True))
    assert [(b.code, b.severity) for b in shadow] == [("ev.shadow", "info")]


def test_real_faults_stay_blocking(released):
    got = steering_blockers(
        replace(
            OPEN,
            mode="off",
            dry_run=True,
            battery_owner_automatic=False,
            lp_plan_exists=False,
        )
    )
    assert all(b.severity == "blocking" for b in got if b.code not in INFO_CODES)
    assert {
        "battery.mode_not_active",
        "battery.dry_run",
        "battery.owner_not_automatic",
        "battery.not_planned",
    } <= {b.code for b in sb.blocking(got)}
