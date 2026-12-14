"""The five restart scenarios, each ending in a full HA restart and a check hook."""

from __future__ import annotations

import argparse
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from scripts.dashboard_e2e import boot, seed
from scripts.restart_cycle import dashboard_check, harness, versions
from scripts.restart_cycle.result import RestartResult

#: Seed variant of ``scripts.dashboard_e2e.seed`` (confirmed tariffs, no write target).
SEED_SCENARIO = "confirmed"
#: HA version the core-update scenario first boots on (``hacs.json`` minimum).
CORE_UPDATE_FROM_HA_VERSION = "2025.1.0"
PLAN_WAIT_S = 180


@dataclass(frozen=True)
class Scenario:
    name: str
    run: Callable[[RestartResult, argparse.Namespace], None]
    #: Release the first boot runs on (upgrade scenarios only).
    old_version: str | None = None


def check_after_restart(result: RestartResult, state: str) -> None:
    """Hook for the real post-restart checks; for now the entry must be loaded."""
    result.add("integration_loaded", state == "loaded", f"entry state: {state}")


def _restart(
    result: RestartResult,
    session,
    timeout: int,
    prefix: str,
    between: Callable[[], None] | None = None,
) -> bool:
    """Stop the process fully, run ``between``, start again; False if not stopped."""
    stopped = session.stop()
    result.add(f"{prefix}process_stopped", stopped, "hass process exited")
    if not stopped:
        return False
    if between is not None:
        between()
    session.start()
    state = session.wait_settled(timeout)
    result.add("restart_settled", state == "loaded", f"entry state: {state}")
    check_after_restart(result, state)
    if state == "loaded":
        dashboard_check.check_dashboard(
            result, dashboard_check.fetch_states(session.base_url, session.access)
        )
    return True


def _boot(result: RestartResult, session, timeout: int, name: str) -> None:
    session.start()
    state = session.wait_settled(timeout)
    result.add(name, state == "loaded", f"entry state: {state}")


def install(result: RestartResult, args: argparse.Namespace) -> None:
    session = harness.prepare(args.workdir, args.ha_version, args.python, SEED_SCENARIO)
    try:
        _boot(result, session, args.timeout, "boot_settled")
        _restart(result, session, args.timeout, "")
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
            args.workdir, args.ha_version, args.python, SEED_SCENARIO
        )
        try:
            target = session.config / "custom_components" / seed.DOMAIN
            shutil.rmtree(target, ignore_errors=True)
            shutil.copytree(old, target, ignore=shutil.ignore_patterns("__pycache__"))
            _boot(result, session, args.timeout, "old_boot_settled")
            _restart(
                result,
                session,
                args.timeout,
                "old_",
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
    session = harness.prepare(args.workdir, first, args.python, SEED_SCENARIO)
    try:
        _boot(result, session, args.timeout, "boot_settled")
        stopped = session.stop()
        result.add("process_stopped", stopped, "hass process exited")
        if not stopped:
            return
        # The session's own workdir: resolve_workdir(None) would make a new temp dir.
        where = boot.paths(session.workdir, second)
        session.exe = boot.ensure_venv(where["venv"], args.python, second)
        session.start()
        state = session.wait_settled(args.timeout)
        result.add("restart_settled", state == "loaded", f"entry state: {state}")
        check_after_restart(result, state)
    finally:
        session.stop()


def _marker(config: Path) -> list[Path]:
    return sorted((config / ".storage").glob("*.restart_marker"))


def warm(result: RestartResult, args: argparse.Namespace) -> None:
    """Restart right after the first plan: the config dir keeps plan and marker."""
    session = harness.prepare(args.workdir, args.ha_version, args.python, SEED_SCENARIO)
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
        _restart(result, session, args.timeout, "")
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
    )
}
CHOICES = [*SCENARIOS, "all"]
