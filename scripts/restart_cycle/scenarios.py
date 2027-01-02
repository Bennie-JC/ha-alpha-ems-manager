"""The six restart scenarios, each ending in a full HA restart and a check hook."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from scripts.dashboard_e2e import boot, drive, expect, lovelace, seed, token
from scripts.restart_cycle import checks, dashboard_check, harness, versions
from scripts.restart_cycle.result import RestartResult

#: Seed variant of ``scripts.dashboard_e2e.seed``: confirmed tariffs and control on
#: the simulated inverter, so the plan check can see the battery being steered.
SEED_SCENARIO = seed.WRITE_SCENARIO
LOG_FILE = "home-assistant.log"
#: HA version the core-update scenario first boots on (``hacs.json`` minimum).
CORE_UPDATE_FROM_HA_VERSION = "2025.6.0"
PLAN_WAIT_S = 180
#: Bound of the wait for the first boot's state to reach the disk before a stop.
SAVE_WAIT_S = 30
QUARTER_S = 900.0
#: Earliest second of a quarter at which a restart starts Home Assistant again. A
#: refresh within ``PLAN_ADMISSION_LOOKBACK_SECONDS`` (120 s) of a quarter start is
#: a boundary refresh (``execution.is_boundary_refresh``): once the LP steers, it
#: fixes the schedule of that whole quarter. A takeover there, while the seeded
#: SoC still needs no charge, froze a hold, and the charge the plan check's SoC
#: nudges then create could not start before the next boundary, long after the
#: check gave up (nightly run 53292072457, core-update). After the lookback and the
#: quarter tick at second 5, no refresh of the restarted core is such a refresh.
RESTART_EARLIEST_S = 130.0
#: Latest second: the plan check's nudges (``checks.PLAN_CYCLE_BOUND`` times
#: ``drive.NUDGE_INTERVAL_S``) must end before the next boundary; two more nudge
#: intervals cover the settle after the start.
RESTART_LATEST_S = QUARTER_S - (checks.PLAN_CYCLE_BOUND + 2) * drive.NUDGE_INTERVAL_S


@dataclass(frozen=True)
class Scenario:
    name: str
    run: Callable[[RestartResult, argparse.Namespace], None]
    #: Release the first boot runs on (upgrade scenarios only).
    old_version: str | None = None


def _reserve(args: argparse.Namespace) -> str:
    return getattr(args, "emergency_reserve", "off")


def _delete(base_url: str, access: str, path: str) -> None:
    request = urllib.request.Request(
        base_url + path, method="DELETE", headers={"Authorization": f"Bearer {access}"}
    )
    urllib.request.urlopen(request, timeout=15).close()


def _open_flow(session, path: str, body: dict) -> dict:
    """Start a flow over the API, then abort it so it leaves nothing behind."""
    answer = drive._post(session.base_url, session.access, path, body)
    if answer.get("flow_id"):
        _delete(session.base_url, session.access, f"{path}/{answer['flow_id']}")
    return answer


def _registry_entity_ids(ws) -> list[str]:
    """The domain's enabled registry entries: the ones the state machine must hold.

    A disabled entry (``disabled_by`` set: created disabled by default, or
    disabled by a registry migration such as #5314's) never gets a state, so it
    is not expected there.
    """
    rows = ws.command({"type": "config/entity_registry/list"})  # the result list
    return [
        row["entity_id"]
        for row in rows or []
        if row.get("platform") == seed.DOMAIN and not row.get("disabled_by")
    ]


def _guarded(name: str, collect: Callable[[], checks.Check]) -> checks.Check:
    """A collection error is a failed check, never a skipped one."""
    try:
        return collect()
    except Exception as err:
        return checks.Check(name, False, f"{type(err).__name__}: {err}")


def post_restart_checks(
    result: RestartResult, session, name: str, args: argparse.Namespace
) -> None:
    """Collect from the real core and record the six named checks."""
    base, access = session.base_url, session.access
    reserve = _reserve(args)
    lovelace.connect(base, access).close()  # an auth failure is a harness error

    def plan() -> checks.Check:
        drive.set_control_mode(base, access, drive.WRITE_CONTROL_MODE)
        found = drive.drive(
            base,
            access,
            seed.WRITE_SCENARIO,
            timeout_s=checks.PLAN_CYCLE_BOUND * drive.NUDGE_INTERVAL_S,
        )
        # The first look is cycle 1; every nudge is one more plan cycle.
        return checks.check_plan(
            drive.states(base, access), found["nudges"] + 1, reserve
        )

    def entities() -> checks.Check:
        # A fresh socket per use: HA drops one that sat idle (this client never
        # answers its heartbeat pings) during the minutes the plan check takes.
        ws = lovelace.connect(base, access)
        try:
            ids = _registry_entity_ids(ws)
        finally:
            ws.close()
        return checks.check_entities(drive.states(base, access), ids)

    def flows() -> checks.Check:
        entries = token.api_get(base, access, "/api/config/config_entries/entry")
        entry = next(e for e in entries if e["domain"] == seed.DOMAIN)
        options = _open_flow(
            session,
            "/api/config/config_entries/options/flow",
            {"handler": entry["entry_id"]},
        )
        config = _open_flow(
            session,
            "/api/config/config_entries/flow",
            {"handler": seed.DOMAIN, "show_advanced_options": False},
        )
        return checks.check_flows(options, config)

    def log() -> checks.Check:
        path = session.config / LOG_FILE
        return checks.check_log(path.read_text(errors="replace"))

    def repairs() -> checks.Check:
        ws = lovelace.connect(base, access)
        try:
            reply = ws.command({"type": "repairs/list_issues"})
        finally:
            ws.close()
        issues = (reply or {}).get("issues") or []
        return checks.check_repairs(name, issues, seed.DOMAIN)

    for check_name, collect in (
        ("plan_steering", plan),
        ("entities_loaded", entities),
        ("flows_render", flows),
        (
            "dashboard_exists",
            lambda: checks.check_dashboard(boot.dashboards(session.config)),
        ),
        ("log_clean", log),
        ("repairs_expected", repairs),
    ):
        result.checks.append(_guarded(check_name, collect))


def check_after_restart(
    result: RestartResult, session, name: str, args: argparse.Namespace, state: str
) -> None:
    """The entry must be loaded; then the six post-restart checks run."""
    result.add("integration_loaded", state == "loaded", f"entry state: {state}")
    if state == "loaded":
        post_restart_checks(result, session, name, args)
        return
    for check_name in checks.CHECK_NAMES:  # never skipped silently
        result.add(check_name, False, f"not run: entry state {state}")


def restart_wait_seconds(now: datetime) -> float:
    """Seconds to wait before a restart so its plan check fits in one quarter.

    Zero while ``now`` sits within ``RESTART_EARLIEST_S`` .. ``RESTART_LATEST_S``
    of its quarter, else the time until the next instant that does.
    """
    elapsed = (now - seed.quarter_start_of(now)).total_seconds()
    if RESTART_EARLIEST_S <= elapsed <= RESTART_LATEST_S:
        return 0.0
    if elapsed < RESTART_EARLIEST_S:
        return RESTART_EARLIEST_S - elapsed
    return QUARTER_S - elapsed + RESTART_EARLIEST_S


def wait_for_plan_window(
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], None] = time.sleep,
) -> float:
    """Block until a restart may start Home Assistant again; return the wait."""
    wait_s = restart_wait_seconds(now())
    print(f"restart: starting in {wait_s:.0f}s (plan check window)", flush=True)
    if wait_s > 0:
        sleep(wait_s)
    return wait_s


def _restart(
    result: RestartResult,
    session,
    timeout: int,
    prefix: str,
    name: str,
    args: argparse.Namespace,
    between: Callable[[], None] | None = None,
) -> bool:
    """Stop the process fully, run ``between``, start again; False if not stopped."""
    stopped = session.stop()
    result.add(f"{prefix}process_stopped", stopped, "hass process exited")
    if not stopped:
        return False
    if between is not None:
        between()
    wait_for_plan_window()
    session.start()
    state = session.wait_settled(timeout)
    result.add("restart_settled", state == "loaded", f"entry state: {state}")
    check_after_restart(result, session, name, args, state)
    if state == "loaded":
        # The seeded entry is named "Test EMS", so its entities start with
        # ``test_ems_`` rather than the default ``alpha_ems_`` of a stock install.
        dashboard_check.check_dashboard(
            result,
            dashboard_check.fetch_states(session.base_url, session.access),
            profile=dashboard_check.SEED_PROFILE,
            prefix=seed.ENTITY_PREFIX,
            skip_keys=dashboard_check.not_created(_reserve(args)),
        )
    return True


def _boot(result: RestartResult, session, timeout: int, name: str) -> None:
    session.start()
    state = session.wait_settled(timeout)
    result.add(name, state == "loaded", f"entry state: {state}")


def install(result: RestartResult, args: argparse.Namespace) -> None:
    # The default seed, as warm, core-update and the upgrades use: its charge is
    # due from the current quarter. A ``charge_ahead`` trough opens 4 to 19
    # minutes after the seed (``seed.WRITE_CHARGE_LEAD`` plus the quarter phase),
    # well past the plan check's window of ``checks.PLAN_CYCLE_BOUND`` nudges
    # after the restart, so no charge write could ever be seen in time.
    session = harness.prepare(
        args.workdir, args.ha_version, args.python, SEED_SCENARIO, _reserve(args)
    )
    try:
        _boot(result, session, args.timeout, "boot_settled")
        if not wait_first_boot_saved(result, session.config):
            return
        _restart(result, session, args.timeout, "", "install", args)
    finally:
        session.stop()


def _upgrade(version: str) -> Callable[[RestartResult, argparse.Namespace], None]:
    def scenario(result: RestartResult, args: argparse.Namespace) -> None:
        try:
            old = versions.extract_release(version)
        except versions.RestartCycleError as err:
            result.add("old_version_available", False, str(err))
            return
        result.add("old_version_available", True, f"extracted {version}")
        session = harness.prepare(
            args.workdir, args.ha_version, args.python, SEED_SCENARIO, _reserve(args)
        )
        try:
            target = session.config / "custom_components" / seed.DOMAIN
            shutil.rmtree(target, ignore_errors=True)
            shutil.copytree(old, target, ignore=shutil.ignore_patterns("__pycache__"))
            # The old release migrates the seeded entry to its own minor version,
            # not to the working tree's: wait for that one, never guess.
            minor = _release_minor_version(target)
            if minor is None:
                result.add(
                    "first_boot_state_saved",
                    False,
                    f"CONFIG_ENTRY_MINOR_VERSION not found in {version} const.py",
                )
                return
            _boot(result, session, args.timeout, "old_boot_settled")
            if not wait_first_boot_saved(result, session.config, minor=minor):
                return
            _restart(
                result,
                session,
                args.timeout,
                "old_",
                f"upgrade-beta{version.rsplit('.', 1)[-1]}",
                args,
                between=lambda: seed.copy_integration(session.config),  # new code
            )
        finally:
            session.stop()
            shutil.rmtree(old.parents[1], ignore_errors=True)

    return scenario


def core_update(result: RestartResult, args: argparse.Namespace) -> None:
    first, second = args.ha_from_version, args.ha_version
    result.ha_version = first
    result.ha_version_after = second
    if first == second:
        result.add("core_versions_differ", False, f"both are {first}")
        return
    result.add("core_versions_differ", True, f"{first} -> {second}")
    session = harness.prepare(
        args.workdir, first, args.python, SEED_SCENARIO, _reserve(args)
    )
    try:
        _boot(result, session, args.timeout, "boot_settled")
        if not wait_first_boot_saved(result, session.config):
            return
        stopped = session.stop()
        result.add("process_stopped", stopped, "hass process exited")
        if not stopped:
            return
        # The session's own workdir: resolve_workdir(None) would make a new temp dir.
        where = boot.paths(session.workdir, second)
        session.exe = boot.ensure_venv(where["venv"], args.python, second)
        wait_for_plan_window()
        session.start()
        state = session.wait_settled(args.timeout)
        result.add("restart_settled", state == "loaded", f"entry state: {state}")
        check_after_restart(result, session, "core-update", args, state)
    finally:
        session.stop()


def _marker(config: Path) -> list[Path]:
    return sorted((config / ".storage").glob("*.restart_marker"))


def _entry_migration_saved(config: Path, minor: int | None = None) -> bool:
    """True once the stored EMS config entry sits on ``minor`` (default: current)."""
    from custom_components.alpha_ems_manager.const import (
        CONFIG_ENTRY_MINOR_VERSION,
        DOMAIN,
    )

    if minor is None:
        minor = CONFIG_ENTRY_MINOR_VERSION
    try:
        store = json.loads((config / ".storage" / "core.config_entries").read_text())
        entries = store["data"]["entries"]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return any(
        entry.get("domain") == DOMAIN and entry.get("minor_version") == minor
        for entry in entries
    )


def _dashboard_record_saved(config: Path) -> bool:
    """True once ``.storage/<domain>.dashboard.<entry_id>`` holds a non-empty hash.

    That Store (``ems_runtime/dashboard_sync.py``: ``DASHBOARD_STORAGE_KEY``) is
    what ``decide_dashboard_action`` reads as ``stored_hash``; a boot that stops
    before it is written makes the next boot see an owner-modified dashboard.
    """
    from custom_components.alpha_ems_manager.const import DOMAIN

    for path in (config / ".storage").glob(f"{DOMAIN}.dashboard.*"):
        try:
            record = json.loads(path.read_text())["data"]["hash"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if record:
            return True
    return False


def _wait_entry_migration_saved(
    config: Path, wait_s: float = SAVE_WAIT_S, minor: int | None = None
) -> bool:
    """Wait until the first boot's entry migration is on disk before the restart.

    The seeded entry is an old-minor FQP setup, so the first boot migrates it and
    raises the (non-persistent) ``fqp_no_longer_needed`` notice. If the process
    stops before the delayed ``core.config_entries`` write, the second boot
    migrates again and raises the notice again, which is not what a warm restart
    does. Waiting for the write makes the restart start from the saved entry.
    """
    deadline = time.monotonic() + wait_s
    while not _entry_migration_saved(config, minor):
        if time.monotonic() > deadline:
            return False
        time.sleep(1)
    return True


def _wait_dashboard_record_saved(config: Path, wait_s: float = SAVE_WAIT_S) -> bool:
    """Wait until the first boot's dashboard record (hash) is on disk."""
    deadline = time.monotonic() + wait_s
    while not _dashboard_record_saved(config):
        if time.monotonic() > deadline:
            return False
        time.sleep(1)
    return True


#: ``CONFIG_ENTRY_MINOR_VERSION = 8`` or, as const.py spells it,
#: ``CONFIG_ENTRY_MINOR_VERSION: Final = 8``.
_MINOR_VERSION_LINE = re.compile(
    r"^CONFIG_ENTRY_MINOR_VERSION\s*(?::[^=\n]*)?=\s*(\d+)\s*(?:#.*)?$", re.M
)


def _release_minor_version(integration: Path) -> int | None:
    """``CONFIG_ENTRY_MINOR_VERSION`` of an extracted release, None if unreadable."""
    try:
        text = (integration / "const.py").read_text()
    except OSError:
        return None
    found = _MINOR_VERSION_LINE.search(text)
    return int(found.group(1)) if found else None


def wait_first_boot_saved(
    result: RestartResult,
    config: Path,
    wait_s: float = SAVE_WAIT_S,
    minor: int | None = None,
) -> bool:
    """Block until entry and dashboard record are saved; record the outcome."""
    started = time.monotonic()
    entry_ok = _wait_entry_migration_saved(config, wait_s, minor)
    left = max(0.0, wait_s - (time.monotonic() - started))
    dashboard_ok = _wait_dashboard_record_saved(config, left)
    took = time.monotonic() - started
    missing = [
        name
        for name, ok in (
            ("core.config_entries", entry_ok),
            ("dashboard record", dashboard_ok),
        )
        if not ok
    ]
    detail = (
        f"saved after {took:.1f}s"
        if not missing
        else f"not saved within {wait_s:.0f}s: {', '.join(missing)}"
    )
    print(f"first boot state: {detail}", flush=True)
    result.add("first_boot_state_saved", not missing, detail)
    return not missing


def warm(result: RestartResult, args: argparse.Namespace) -> None:
    """Restart right after the first plan: the config dir keeps plan and marker.

    The plan-window wait before the restart (at most one quarter) stays well
    inside the marker's validity, so the restart is still a warm one.
    """
    session = harness.prepare(
        args.workdir, args.ha_version, args.python, SEED_SCENARIO, _reserve(args)
    )
    try:
        _boot(result, session, args.timeout, "boot_settled")
        deadline = time.monotonic() + PLAN_WAIT_S
        while not _marker(session.config) and time.monotonic() < deadline:
            time.sleep(2)
        result.add(
            "plan_marker_written",
            bool(_marker(session.config)),
            f"restart marker files: {len(_marker(session.config))}",
        )
        if not wait_first_boot_saved(result, session.config):
            return
        _restart(result, session, args.timeout, "", "warm", args)
    finally:
        session.stop()


#: How long before the planned charge opens the process is stopped.
PLANNED_CHARGE_RESTART_LEAD_S = 30.0
#: The restart settles, then the charge is admitted before its window opens or, when
#: the restart landed more than the admission lookback into it, re-anchored to the
#: next quarter boundary: one quarter at the latest, plus the refresh that arms it.
PLANNED_CHARGE_WRITE_TIMEOUT_S = drive.WRITE_DRIVE_TIMEOUT_S


def planned_charge_start(config: Path) -> datetime | None:
    """The first quarter of the seeded charge trough, read from the price store."""
    for path in (config / ".storage").glob("*.prices"):
        days = json.loads(path.read_text()).get("data", {}).get("days", {})
        prices = {k: v for day in days.values() for k, v in day["prices"].items()}
        if not prices:
            continue
        cheapest = min(prices, key=lambda key: prices[key])
        return datetime.fromisoformat(cheapest)
    return None


def planned_charge(result: RestartResult, args: argparse.Namespace) -> None:
    """Restart just before a planned charge opens; it must still be written.

    The first boot plans a charge in a future quarter. The process is stopped a
    short time before that quarter opens and started again, so the LP takes over
    at the boundary or more than the admission lookback into it. Either way a
    charge, with power and enable, must reach the simulated inverter within one
    quarter of the restart. Before the re-anchoring rule a takeover later than the
    lookback left the charge unadmitted.
    """
    session = harness.prepare(
        args.workdir,
        args.ha_version,
        args.python,
        SEED_SCENARIO,
        _reserve(args),
        charge_ahead=True,
    )
    try:
        _boot(result, session, args.timeout, "boot_settled")
        start = planned_charge_start(session.config)
        result.add("planned_charge_seeded", start is not None, f"trough start: {start}")
        if start is None or not wait_first_boot_saved(result, session.config):
            return
        wait_s = (
            start - datetime.now(UTC)
        ).total_seconds() - PLANNED_CHARGE_RESTART_LEAD_S
        print(
            f"planned-charge: trough opens {start}, stopping in {wait_s:.0f}s",
            flush=True,
        )
        if wait_s > 0:
            time.sleep(wait_s)
        stopped = session.stop()
        result.add("process_stopped", stopped, "hass process exited")
        if not stopped:
            return
        session.start()
        state = session.wait_settled(args.timeout)
        result.add("restart_settled", state == "loaded", f"entry state: {state}")
        if state != "loaded":
            return
        print("planned-charge: restarted, waiting for the charge write", flush=True)
        drive.drive(
            session.base_url,
            session.access,
            seed.WRITE_SCENARIO,
            timeout_s=PLANNED_CHARGE_WRITE_TIMEOUT_S,
        )
        problems = expect.write_problems(drive.states(session.base_url, session.access))
        result.add("planned_charge_written", not problems, "; ".join(problems))
    finally:
        session.stop()


SCENARIOS: dict[str, Scenario] = {
    s.name: s
    for s in (
        Scenario("install", install),
        Scenario("upgrade-beta63", _upgrade("1.0.0-beta.63"), "1.0.0-beta.63"),
        Scenario("upgrade-beta64", _upgrade("1.0.0-beta.64"), "1.0.0-beta.64"),
        Scenario("core-update", core_update),
        Scenario("warm", warm),
        Scenario("planned-charge", planned_charge),
    )
}
CHOICES = [*SCENARIOS, "all"]
