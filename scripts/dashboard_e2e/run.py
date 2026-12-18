"""Chain boot, browser checks and teardown for the dashboard release check.

``python -m scripts.dashboard_e2e.run --ha-version X --artifacts-dir D
[--inject-broken-card]``. Prints the JSON report; exit 0 only for a clean dashboard.
Needs ``playwright`` and Chromium in the harness venv.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from scripts.dashboard_e2e import (
    RELEASE_CHECK_HA_VERSION,
    boot,
    browser,
    drive,
    expect,
    lovelace,
    token,
)

REPO_ROOT = boot.REPO_ROOT


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.dashboard_e2e.run",
        description=(
            "Boot HA per scenario, check every dashboard view in NL and EN and "
            "assert the explanation and the blocking notice."
        ),
    )
    parser.add_argument("--ha-version", default=RELEASE_CHECK_HA_VERSION)
    parser.add_argument("--artifacts-dir", type=Path, required=True)
    parser.add_argument("--workdir", type=Path, default=None)
    parser.add_argument("--timeout", type=int, default=boot.LOAD_TIMEOUT_S)
    parser.add_argument(
        "--inject-broken-card",
        action="store_true",
        help="Add one invalid card to the dashboard first, to prove the failure path.",
    )
    return parser


def start_boot(
    args: argparse.Namespace, workdir: Path, scenario: str = "blocked"
) -> tuple[dict, int]:
    """Run boot with --keep-running; return its ``done`` status and the pid."""
    cmd = [
        sys.executable, "-m", "scripts.dashboard_e2e.boot",
        "--ha-version", args.ha_version, "--workdir", str(workdir),
        "--timeout", str(args.timeout), "--expect-dashboard", "--keep-running",
        "--scenario", scenario,
    ]  # fmt: skip
    proc = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True)
    lines = [json.loads(x) for x in proc.stdout.splitlines() if x.startswith("{")]
    done = next((x for x in lines if x.get("step") == "done"), None)
    if proc.returncode != 0 or done is None:
        raise RuntimeError(f"boot failed: {proc.stdout[-500:]} {proc.stderr[-500:]}")
    return done, int(done["pid"])


def stop_ha(pid: int, wait_s: float = 30.0) -> None:
    """SIGTERM HA and wait until it is gone, so the next scenario starts clean."""
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, signal.SIGTERM)
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            os.kill(pid, 0)  # raises ProcessLookupError once it has exited
            time.sleep(0.5)


#: How long the regenerated dashboard may take after a language change.
LANGUAGE_TIMEOUT_S = 60.0


def dashboard_in_language(config: dict, language: str) -> bool:
    """Whether the managed dashboard carries the plan view title of ``language``."""
    wanted = expect.view_title("view_plan", language)
    return any(view.get("title") == wanted for view in config.get("views", []))


def set_language_and_wait(
    base_url: str,
    access: str,
    language: str,
    *,
    timeout_s: float = LANGUAGE_TIMEOUT_S,
    sleep=time.sleep,
    clock=time.monotonic,
) -> None:
    """Switch HA's language, then wait until the dashboard was regenerated in it."""
    lovelace.set_language(base_url, access, language)
    deadline = clock() + timeout_s
    while True:
        ws = lovelace.connect(base_url, access)
        try:
            config = lovelace.get_config(ws)
        finally:
            ws.close()
        if dashboard_in_language(config, language):
            return
        if clock() >= deadline:
            raise TimeoutError(f"dashboard not regenerated in {language!r}")
        sleep(1.0)


def run_write_scenario(
    args: argparse.Namespace, workdir: Path, scenario: str = expect.WRITE_SCENARIO
) -> list[str]:
    """Boot the write scenario, drive it and return the problems with the write.

    Active control, the write-target markers and the simulated inverter exist only
    in this one boot; the recorded write is read back from the simulated entities.
    """
    pid = None
    try:
        done, pid = start_boot(args, workdir, scenario)
        base_url = done["base_url"]
        access = json.loads(token.token_path(workdir).read_text())["access_token"]
        driven = drive.drive(
            base_url,
            access,
            scenario,
            timeout_s=drive.WRITE_DRIVE_TIMEOUT_S,
        )
        print(
            json.dumps({"scenario": scenario, "drive": driven}),
            file=sys.stderr,
        )
        return expect.write_problems(drive.states(base_url, access))
    finally:
        if pid is not None:
            stop_ha(pid)


def _check_text(scenario: str, states: list, language: str, text: str) -> list[str]:
    return expect.missing(scenario, language, text, states) + expect.value_problems(
        scenario, states
    )


def save_ha_logs(workdir: Path, artifacts: Path, scenario: str) -> None:
    """Copy the HA log into the artifacts and print its last traceback; never raises."""
    try:
        artifacts.mkdir(parents=True, exist_ok=True)
        for name in ("hass.out", "config/home-assistant.log"):
            source = workdir / name
            if source.is_file():
                target = artifacts / f"{scenario}-{Path(name).name}"
                shutil.copyfile(source, target)
        log = workdir / "hass.out"
        if log.is_file():
            text = log.read_text(errors="replace")
            at = text.rfind("Traceback (most recent call last)")
            tail = text[at:] if at >= 0 else text[-2000:]
            print(f"--- HA log tail ({scenario}) ---\n{tail[-4000:]}", file=sys.stderr)
    except OSError as err:
        print(f"could not save the HA log: {err}", file=sys.stderr)


def run(args: argparse.Namespace) -> int:
    try:
        artifacts = browser.check_artifacts_dir(args.artifacts_dir, REPO_ROOT)
        workdir = boot.resolve_workdir(args.workdir)
    except ValueError as err:
        print(json.dumps({"ok": False, "error": str(err)}))
        return 2
    results: list[browser.PageResult] = []
    for scenario in expect.SCENARIOS:
        pid = None
        try:
            done, pid = start_boot(args, workdir, scenario)
            base_url = done["base_url"]
            access = json.loads(token.token_path(workdir).read_text())["access_token"]
            if args.inject_broken_card:
                lovelace.inject_broken_card(base_url, access)
            ws = lovelace.connect(base_url, access)
            try:
                views = lovelace.view_paths(lovelace.get_config(ws))
            finally:
                ws.close()
            driven = drive.drive(base_url, access, scenario)
            print(json.dumps({"scenario": scenario, "drive": driven}), file=sys.stderr)
            states = drive.states(base_url, access)
            results += browser.check_views(
                base_url, access, views, artifacts, lovelace.DASHBOARD_URL_PATH,
                # An injected broken card makes the dashboard user-edited, so it
                # never follows the language: do not wait for it then.
                lovelace.set_language if args.inject_broken_card
                else set_language_and_wait,
                scenario=scenario,
                check_text=functools.partial(_check_text, scenario, states),
            )  # fmt: skip
        except Exception as err:  # report, never hide
            save_ha_logs(workdir, artifacts, scenario)
            print(
                json.dumps(
                    {
                        "ok": False,
                        "scenario": scenario,
                        "error": f"{type(err).__name__}: {err}",
                    }
                )
            )
            return 1
        finally:
            if pid is not None:
                stop_ha(pid)
    # ``charge_write`` first, then the mid-quarter takeover of the same charge.
    for write_scenario in expect.WRITE_SCENARIOS:
        try:
            write_problems = run_write_scenario(args, workdir, write_scenario)
        except Exception as err:  # report, never hide
            write_problems = [f"{type(err).__name__}: {err}"]
        if write_problems:
            report_key = (
                "write_scenario"
                if write_scenario == expect.WRITE_SCENARIO
                else f"{write_scenario}_scenario"
            )
            print(json.dumps({"ok": False, report_key: write_problems}))
            return 1
    report = browser.build_report(results)
    print(json.dumps(report, indent=2, sort_keys=True))
    return browser.exit_code(report)


def main(argv: list[str] | None = None) -> int:
    return run(build_parser().parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
