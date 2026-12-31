"""The six post-restart checks on canned states, flow answers and log text."""

import argparse
import json

import pytest

from scripts.dashboard_e2e import expect, seed
from scripts.restart_cycle import checks, scenarios
from scripts.restart_cycle.result import RestartResult

CUTOFF = checks.CUTOFF_ENTITY


def _state(entity_id, state="on", **attributes):
    return {"entity_id": entity_id, "state": state, "attributes": attributes}


# --- entities -----------------------------------------------------------------


def test_entities_pass_when_readable():
    states = [_state("sensor.a", "1"), _state("sensor.b", "x")]
    assert checks.check_entities(states, ["sensor.a", "sensor.b"]).ok


def test_unknown_entity_with_a_reason_passes():
    states = [_state("sensor.a", "unknown", unavailable_reason="no_data")]
    assert checks.check_entities(states, ["sensor.a"]).ok


@pytest.mark.parametrize("raw", ["unknown", "unavailable"])
def test_unknown_entity_without_a_reason_fails(raw):
    check = checks.check_entities([_state("sensor.a", raw)], ["sensor.a"])
    assert not check.ok and "without a reason" in check.detail


def test_missing_entity_and_empty_list_fail():
    assert not checks.check_entities([], ["sensor.a"]).ok
    assert not checks.check_entities([_state("sensor.a")], []).ok


# --- flows --------------------------------------------------------------------


def test_flows_pass_on_form_and_menu():
    assert checks.check_flows({"type": "form"}, {"type": "menu"}).ok


@pytest.mark.parametrize(
    ("options", "config"),
    [(None, {"type": "form"}), ({"type": "form"}, {"type": "abort"})],
)
def test_flows_fail_when_one_does_not_render(options, config):
    assert not checks.check_flows(options, config).ok


# --- dashboard ----------------------------------------------------------------


def test_dashboard_check():
    assert checks.check_dashboard(["x", "alpha-ems"]).ok
    assert not checks.check_dashboard(["x"]).ok


# --- plan ---------------------------------------------------------------------


def _steering(reserve="off", cutoff=None, **extra):
    states = [
        _state(expect.SIM_POWER_ENTITY, "-2", writes=[-2.0]),
        _state(expect.SIM_ENABLE_ENTITY, "on", writes=[True]),
        _state("sensor.test_ems_plan", "ok", **extra),
    ]
    if reserve == "on_raised":
        states.append(_state("sensor.test_ems_emergency_reserve_percent", "40"))
    if cutoff is not None:
        states.append(_state(CUTOFF, str(cutoff), writes=[cutoff]))
    return states


@pytest.mark.parametrize("reserve", seed.EMERGENCY_RESERVE_STATES)
def test_plan_passes_in_every_reserve_state(reserve):
    cutoff = 45 if reserve == "on_raised" else None
    assert checks.check_plan(_steering(reserve, cutoff), 1, reserve).ok


@pytest.mark.parametrize("reserve", seed.EMERGENCY_RESERVE_STATES)
def test_plan_fails_on_lp_missing_in_every_reserve_state(reserve):
    cutoff = 45 if reserve == "on_raised" else None
    states = _steering(reserve, cutoff, fallback_reason="lp_missing")
    check = checks.check_plan(states, 1, reserve)
    assert not check.ok and "lp_missing" in check.detail


@pytest.mark.parametrize("reserve", seed.EMERGENCY_RESERVE_STATES)
def test_plan_fails_while_recovering_in_every_reserve_state(reserve):
    cutoff = 45 if reserve == "on_raised" else None
    states = _steering(reserve, cutoff, fallback_reason="lp_recovering")
    check = checks.check_plan(states, 1, reserve)
    assert not check.ok and "recovering" in check.detail


def test_plan_fails_beyond_the_cycle_bound_and_without_steering():
    ok = _steering()
    assert checks.check_plan(ok, checks.PLAN_CYCLE_BOUND, "off").ok
    assert not checks.check_plan(ok, checks.PLAN_CYCLE_BOUND + 1, "off").ok
    assert not checks.check_plan([_state("sensor.x")], 1, "off").ok


def test_raised_reserve_higher_floor_wins():
    low = _steering("on_raised", cutoff=20)  # reserve is 40: the floor lost
    assert not checks.check_plan(low, 1, "on_raised").ok
    assert checks.check_plan(_steering("on_raised", 40), 1, "on_raised").ok
    # a reserve that is not above zero is not "raised" at all
    flat = [*_steering("off"), _state("sensor.t_emergency_reserve_percent", "0")]
    assert not checks.check_plan(flat, 1, "on_raised").ok


def test_plan_rejects_an_unknown_reserve_state():
    with pytest.raises(ValueError, match="unknown"):
        checks.check_plan([], 1, "sometimes")


def test_plan_cycle_bound_is_defined_once():
    assert isinstance(checks.PLAN_CYCLE_BOUND, int) and checks.PLAN_CYCLE_BOUND > 0
    from pathlib import Path

    hits = [
        p
        for p in Path("scripts").rglob("*.py")
        if "PLAN_CYCLE_BOUND =" in p.read_text()
    ]
    assert hits == [Path("scripts/restart_cycle/checks.py")]


# --- log ----------------------------------------------------------------------

LOG = (
    "2026-12-14 10:00:00.000 ERROR (MainThread) "
    "[custom_components.alpha_ems_manager.coordinator] boom\n"
    "2026-12-14 10:00:01.000 WARNING (MainThread) "
    "[homeassistant.components.x] other logger\n"
    "2026-12-14 10:00:02.000 INFO (MainThread) "
    "[custom_components.alpha_ems_manager] fine\n"
)


def test_log_fails_on_integration_error_and_warning():
    assert not checks.check_log(LOG).ok
    warn = LOG.replace("ERROR", "WARNING")
    assert not checks.check_log(warn).ok
    root = "x WARNING (MainThread) [custom_components.alpha_ems_manager] w\n"
    assert not checks.check_log(root).ok


def test_log_ignores_other_loggers_and_levels():
    other = LOG.splitlines()[1:]
    assert checks.check_log("\n".join(other)).ok
    assert checks.check_log("").ok


def test_log_allows_nothing_by_default_but_accepts_an_allow_list():
    assert not checks.check_log(LOG).ok
    assert checks.check_log(LOG, allow=["boom"]).ok


# --- repairs ------------------------------------------------------------------


def _issue(issue_id, domain="alpha_ems_manager"):
    return {"issue_id": issue_id, "domain": domain}


def test_repairs_pass_with_none_and_ignore_other_domains():
    assert checks.check_repairs("install", [], seed.DOMAIN).ok
    assert checks.check_repairs("install", [_issue("x", "hacs")], seed.DOMAIN).ok


def test_repairs_fail_on_unexpected_and_missing(monkeypatch):
    assert not checks.check_repairs("warm", [_issue("x")], seed.DOMAIN).ok
    monkeypatch.setitem(checks.EXPECTED_REPAIRS, "warm", frozenset({"notice"}))
    assert not checks.check_repairs("warm", [], seed.DOMAIN).ok
    assert checks.check_repairs("warm", [_issue("notice")], seed.DOMAIN).ok


def test_every_scenario_has_a_repair_expectation():
    assert set(checks.EXPECTED_REPAIRS) == set(scenarios.SCENARIOS)
    assert not checks.check_repairs("nope", [], seed.DOMAIN).ok


# --- harness seed and wiring --------------------------------------------------


@pytest.mark.parametrize("reserve", seed.EMERGENCY_RESERVE_STATES)
def test_seed_accepts_every_reserve_state(reserve):
    options = seed.entry_options(scenarios.SEED_SCENARIO, reserve)
    assert options["control_execution_enabled"] is True
    assert options.get("emergency_reserve_enabled", False) is (reserve != "off")
    store = seed.config_entries_store("E", "F", scenarios.SEED_SCENARIO, reserve)
    assert store["data"]["entries"]
    if reserve == "on_not_raised":
        assert options["emergency_target_normal"] == 0.0
    if reserve == "on_raised":
        assert "emergency_target_normal" not in options  # default 0.30 applies


def test_seed_rejects_an_unknown_reserve_state():
    with pytest.raises(ValueError, match="unknown"):
        seed.entry_options("confirmed", "sometimes")


def test_cli_accepts_the_three_states():
    from scripts.restart_cycle import run

    for state in seed.EMERGENCY_RESERVE_STATES:
        args = run.build_parser().parse_args(
            ["--out", "x", "--emergency-reserve", state]
        )
        assert args.emergency_reserve == state


class _Session:
    base_url, access = "http://x", "t"

    def __init__(self, config):
        self.config = config


def test_check_after_restart_marks_every_check_failed_when_not_loaded():
    result = RestartResult("install", "1", "1")
    scenarios.check_after_restart(
        result, _Session(None), "install", argparse.Namespace(), "setup_error"
    )
    names = [c.name for c in result.checks]
    assert names == ["integration_loaded", *checks.CHECK_NAMES]
    assert not any(c.ok for c in result.checks)


def test_post_restart_checks_record_the_six_names_and_collection_errors(
    tmp_path, monkeypatch
):
    class WS:
        def command(self, message):
            if message["type"] == "repairs/list_issues":
                return {"result": {"issues": []}}
            return {"result": []}

        def close(self):
            pass

    monkeypatch.setattr(scenarios.lovelace, "connect", lambda *a: WS())
    monkeypatch.setattr(scenarios.drive, "set_control_mode", lambda *a: None)
    monkeypatch.setattr(
        scenarios.drive, "drive", lambda *a, **k: {"reached": True, "nudges": 0}
    )
    monkeypatch.setattr(scenarios.drive, "states", lambda *a: [])
    monkeypatch.setattr(scenarios.token, "api_get", lambda *a: [])  # no entry: error
    (tmp_path / "home-assistant.log").write_text("")
    result = RestartResult("install", "1", "1")
    scenarios.post_restart_checks(
        result, _Session(tmp_path), "install", argparse.Namespace()
    )
    by_name = {c.name: c for c in result.checks}
    assert set(by_name) == set(checks.CHECK_NAMES)
    assert by_name["log_clean"].ok and by_name["repairs_expected"].ok
    assert not by_name["flows_render"].ok  # the error is recorded, not skipped
    assert not by_name["entities_loaded"].ok and not by_name["plan_steering"].ok


_ENABLED = "sensor.test_ems_actual_load_so_far"
_DEFAULT_OFF = "sensor.test_ems_economic_value"  # disabled by default (#5314)
_MIGRATED = "sensor.test_ems_measured_load_so_far"  # disabled by the migration
_USER_OFF = "sensor.test_ems_solve_time"


def _row(entity_id, disabled_by=None, platform=seed.DOMAIN):
    return {"entity_id": entity_id, "platform": platform, "disabled_by": disabled_by}


def _registry_rows():
    return [
        _row(_ENABLED),
        _row(_DEFAULT_OFF, "integration"),
        _row(_MIGRATED, "integration"),
        _row(_USER_OFF, "user"),
        _row("sensor.other", platform="other"),
    ]


def test_registry_entity_ids_skip_disabled_entries_and_other_platforms():
    class WS:
        def command(self, message):
            assert message == {"type": "config/entity_registry/list"}
            return _registry_rows()

    assert scenarios._registry_entity_ids(WS()) == [_ENABLED]


def _entities_check(monkeypatch, tmp_path, states):
    """Run post_restart_checks with a fake core; return the entities_loaded check."""

    class WS:
        def command(self, message):
            if message["type"] == "config/entity_registry/list":
                return _registry_rows()
            if message["type"] == "repairs/list_issues":
                return {"issues": []}
            return []

        def close(self):
            pass

    monkeypatch.setattr(scenarios.lovelace, "connect", lambda *a: WS())
    monkeypatch.setattr(scenarios.drive, "set_control_mode", lambda *a: None)
    monkeypatch.setattr(
        scenarios.drive, "drive", lambda *a, **k: {"reached": True, "nudges": 0}
    )
    monkeypatch.setattr(scenarios.drive, "states", lambda *a: states)
    monkeypatch.setattr(scenarios.token, "api_get", lambda *a: [])
    (tmp_path / "home-assistant.log").write_text("")
    result = RestartResult("warm", "1", "1")
    scenarios.post_restart_checks(
        result, _Session(tmp_path), "warm", argparse.Namespace()
    )
    return {c.name: c for c in result.checks}["entities_loaded"]


def test_entities_loaded_does_not_require_disabled_registry_entries(
    tmp_path, monkeypatch
):
    """Default-off and migrated-off sensors never reach the state machine."""
    check = _entities_check(monkeypatch, tmp_path, [_state(_ENABLED, "1.2")])
    assert check.ok, check.detail
    assert check.detail == "1 entities readable"


def test_entities_loaded_still_fails_when_an_enabled_entity_is_missing(
    tmp_path, monkeypatch
):
    check = _entities_check(
        monkeypatch, tmp_path, [_state(_DEFAULT_OFF, "1"), _state(_MIGRATED, "2")]
    )
    assert not check.ok
    assert check.detail == f"{_ENABLED}: missing from the state machine"


def test_dashboard_check_expects_what_the_seeded_options_create() -> None:
    from scripts.restart_cycle import dashboard_check

    off = dashboard_check.not_created("off")
    on = dashboard_check.not_created("on_raised")
    assert set(dashboard_check.RESERVE_KEYS) <= set(off)
    assert not set(dashboard_check.RESERVE_KEYS) & set(on)
    assert "ng_start_advice_time" in off
    assert "ng_start_advice_time" in on
    for key in dashboard_check.NO_AIRCO_KEYS:
        assert key in off and key in on


def test_dashboard_check_skips_the_airco_sensors_the_seed_does_not_create() -> None:
    """The dashboard lists the airco sensors; the seeded options never create them."""
    import importlib
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import sensor
    from custom_components.alpha_ems_manager.const import CONF_AIRCO_PLANNING_ENABLED
    from scripts.restart_cycle import dashboard_check

    vde = importlib.import_module("scripts.verify_dashboard_entities")
    keys, _ = vde.dashboard_entities(vde.build_profile(dashboard_check.SEED_PROFILE))
    airco = {d.key for d in sensor.EXPECTATION_AIRCO_SENSORS}
    assert set(dashboard_check.NO_AIRCO_KEYS) == airco
    assert airco <= set(keys)
    for scenario in ("blocked", "confirmed", *seed.WRITE_SCENARIOS):
        for reserve in seed.EMERGENCY_RESERVE_STATES:
            options = seed.entry_options(scenario, reserve)
            created = sensor._expectation_descriptions(options, SimpleNamespace())
            assert not airco & {d.key for d in created}, (scenario, reserve)
            assert airco <= set(dashboard_check.not_created(reserve))
    # With airco planning on, the sensors exist, so the skip is seed-specific.
    planned = sensor._expectation_descriptions(
        {**seed.entry_options("confirmed"), CONF_AIRCO_PLANNING_ENABLED: True},
        SimpleNamespace(),
    )
    assert airco <= {d.key for d in planned}


def test_dashboard_check_skips_only_the_named_keys() -> None:
    import importlib

    from scripts.restart_cycle import dashboard_check
    from scripts.restart_cycle.result import RestartResult

    vde = importlib.import_module("scripts.verify_dashboard_entities")
    keys, _ = vde.dashboard_entities(vde.build_profile(dashboard_check.SEED_PROFILE))
    # No states at all: everything expected is missing, the skipped keys are not.
    result = RestartResult("install", "2026.2.3", "1.0.0")
    dashboard_check.check_dashboard(
        result,
        [],
        profile=dashboard_check.SEED_PROFILE,
        skip_keys=dashboard_check.not_created("off"),
    )
    detail = result.checks[-1].detail
    expected = len(keys) - len(dashboard_check.not_created("off"))
    assert f"missing={expected}" in str(detail)


def test_only_the_beta63_upgrade_may_leave_the_fqp_notice_open():
    """The notice comes from the 2.3 -> 2.4 migration: only that upgrade may have it."""
    notice = "fqp_no_longer_needed"
    for name in checks.EXPECTED_REPAIRS:
        assert (notice in checks.OPTIONAL_REPAIRS.get(name, ())) is (
            name == "upgrade-beta63"
        ), name
        assert notice not in checks.EXPECTED_REPAIRS[name], name
    assert checks.check_repairs("upgrade-beta63", [_issue(notice)], seed.DOMAIN).ok
    assert checks.check_repairs("upgrade-beta63", [], seed.DOMAIN).ok
    assert not checks.check_repairs("upgrade-beta64", [_issue(notice)], seed.DOMAIN).ok
    assert not checks.check_repairs("warm", [_issue(notice)], seed.DOMAIN).ok
    other = _issue("something_else")
    assert not checks.check_repairs("upgrade-beta63", [other], seed.DOMAIN).ok


def test_a_dashboard_modified_notice_is_never_tolerated():
    """The first boot's dashboard record is awaited: no scenario may hide the notice."""
    modified = _issue("dashboard_modified_DBD6581EB664400CA18DD9BAFD")
    for name in checks.EXPECTED_REPAIRS:
        assert not checks.check_repairs(name, [modified], seed.DOMAIN).ok, name
    assert not hasattr(checks, "OPTIONAL_REPAIR_PREFIXES")


def _write_entries(config, minor_version):
    from custom_components.alpha_ems_manager.const import DOMAIN

    storage = config / ".storage"
    storage.mkdir(parents=True, exist_ok=True)
    entry = {"domain": DOMAIN, "minor_version": minor_version}
    (storage / "core.config_entries").write_text(
        json.dumps({"data": {"entries": [entry]}})
    )


def test_entry_migration_saved_only_on_current_minor_version(tmp_path):
    from custom_components.alpha_ems_manager.const import CONFIG_ENTRY_MINOR_VERSION

    assert not scenarios._entry_migration_saved(tmp_path)
    _write_entries(tmp_path, 1)
    assert not scenarios._entry_migration_saved(tmp_path)
    _write_entries(tmp_path, CONFIG_ENTRY_MINOR_VERSION)
    assert scenarios._entry_migration_saved(tmp_path)


def test_entry_migration_saved_on_an_old_release_minor_only_when_asked(tmp_path):
    """Upgrade boot: the old release saves its own (lower) minor, not the tree's."""
    from custom_components.alpha_ems_manager.const import CONFIG_ENTRY_MINOR_VERSION

    old_minor = CONFIG_ENTRY_MINOR_VERSION - 1
    _write_entries(tmp_path, 1)  # the seed, not yet rewritten by the old boot
    assert not scenarios._entry_migration_saved(tmp_path, old_minor)
    _write_entries(tmp_path, old_minor)
    assert scenarios._entry_migration_saved(tmp_path, old_minor)
    # Waiting for the tree's minor here can never succeed: the bug of #2358.
    assert not scenarios._entry_migration_saved(tmp_path)


def test_wait_for_entry_migration_gives_up_without_a_save(tmp_path):
    _write_entries(tmp_path, 1)
    assert scenarios._wait_entry_migration_saved(tmp_path, wait_s=0) is False


def test_warm_waits_for_the_saved_migration_before_restarting(monkeypatch, tmp_path):
    order = []
    session = type("S", (), {"config": tmp_path, "stop": lambda self: True})()
    monkeypatch.setattr(scenarios.harness, "prepare", lambda *a, **k: session)
    monkeypatch.setattr(scenarios, "_boot", lambda *a, **k: None)
    monkeypatch.setattr(scenarios, "_marker", lambda config: [tmp_path / "m"])
    monkeypatch.setattr(
        scenarios,
        "wait_first_boot_saved",
        lambda result, config: order.append("wait") or True,
    )
    monkeypatch.setattr(scenarios, "_restart", lambda *a, **k: order.append("restart"))
    args = argparse.Namespace(workdir=None, ha_version="x", python="p", timeout=1)
    monkeypatch.setattr(scenarios, "_reserve", lambda a: "off")
    scenarios.warm(RestartResult("warm", "1", "1"), args)
    assert order == ["wait", "restart"]


# --- reserve guard block ------------------------------------------------------


@pytest.mark.parametrize("guard", seed.RESERVE_GUARDS)
def test_plan_reads_the_guard_choice_in_both_guard_states(guard):
    states = [
        *_steering(),
        _state("sensor.test_ems_reserve", "ok", reserve_guard=guard),
    ]
    assert checks.reserve_guard(states) == guard
    assert checks.check_plan(states, 1, "off", expected_guard=guard).ok


def test_plan_fails_on_a_guard_other_than_the_expected_or_unknown():
    states = [
        *_steering(),
        _state("sensor.test_ems_reserve", "ok", reserve_guard="ems_fallback"),
    ]
    assert not checks.check_plan(states, 1, "off", expected_guard="inverter").ok
    bad = [*_steering(), _state("sensor.test_ems_reserve", "ok", reserve_guard="x")]
    assert not checks.check_plan(bad, 1, "off").ok


def test_plan_without_a_guard_attribute_still_passes_unless_one_is_expected():
    assert checks.reserve_guard(_steering()) is None
    assert checks.check_plan(_steering(), 1, "off").ok
    assert not checks.check_plan(_steering(), 1, "off", expected_guard="inverter").ok
