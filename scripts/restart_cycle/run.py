"""``python -m scripts.restart_cycle.run --out result.json [--ha-version X]``.

Boots a real Home Assistant with the integration and a synthetic simulated
setup, stops the process fully, starts it again on the same config directory and
writes a result JSON. Exit code 1 when any check fails, else 0. Slow and needs
network access (pip): never part of the default pytest run.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from scripts.dashboard_e2e import RELEASE_CHECK_HA_VERSION, boot, seed
from scripts.restart_cycle import harness
from scripts.restart_cycle.result import RestartResult

SCENARIO = "passthrough"
#: Seed variant of ``scripts.dashboard_e2e.seed`` (confirmed tariffs, no write target).
SEED_SCENARIO = "confirmed"


def integration_version() -> str:
    manifest = seed.INTEGRATION_SOURCE / "manifest.json"
    return str(json.loads(manifest.read_text()).get("version", "unknown"))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.restart_cycle.run",
        description="Full stop and start of a real Home Assistant, with a result JSON.",
    )
    parser.add_argument("--out", type=Path, required=True, help="Result JSON path.")
    parser.add_argument(
        "--ha-version",
        default=RELEASE_CHECK_HA_VERSION,
        help="Home Assistant version to install (default: the release-check pin).",
    )
    parser.add_argument("--workdir", type=Path, default=None)
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--timeout", type=int, default=boot.LOAD_TIMEOUT_S)
    return parser


def scenario_passthrough(result: RestartResult, args: argparse.Namespace) -> None:
    """Boot, restart, and require the entry to be loaded both times."""
    session = harness.prepare(args.workdir, args.ha_version, args.python, SEED_SCENARIO)
    try:
        session.start()
        state = session.wait_settled(args.timeout)
        result.add("boot_settled", state == "loaded", f"entry state: {state}")
        stopped = session.stop()
        result.add("process_stopped", stopped, "hass process exited")
        if not stopped:
            return
        session.start()
        state = session.wait_settled(args.timeout)
        result.add("restart_settled", state == "loaded", f"entry state: {state}")
    finally:
        session.stop()


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    result = RestartResult(SCENARIO, args.ha_version, integration_version())
    try:
        scenario_passthrough(result, args)
    except Exception as err:  # the JSON is written even when the harness breaks
        result.add("harness", False, f"{type(err).__name__}: {err}")
    result.write(args.out)
    print(json.dumps(result.as_dict(), sort_keys=True))
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main())
