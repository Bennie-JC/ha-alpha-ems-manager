"""``python -m scripts.restart_cycle.run --out result.json [--scenario S]``.

Runs the restart scenarios (install, upgrade from beta.63 and beta.64, HA core
update, warm restart): boots a real Home Assistant on a synthetic simulated
setup, stops the process fully, starts it again on the same config directory and
writes a result JSON with one entry per scenario. Exit code 1 when any check
fails, else 0. Slow and needs network access (pip): never part of the default
pytest run.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from scripts.dashboard_e2e import RELEASE_CHECK_HA_VERSION, boot, seed
from scripts.restart_cycle import scenarios
from scripts.restart_cycle.result import SCHEMA_VERSION, RestartResult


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
    parser.add_argument(
        "--ha-from-version",
        default=scenarios.CORE_UPDATE_FROM_HA_VERSION,
        help="core-update only: the Home Assistant version of the first boot.",
    )
    parser.add_argument(
        "--scenario",
        choices=scenarios.CHOICES,
        default="install",
        help="Scenario to run, or all (default: install).",
    )
    parser.add_argument(
        "--emergency-reserve",
        choices=seed.EMERGENCY_RESERVE_STATES,
        default="off",
        help="Emergency-reserve state of the seeded setup (default: off).",
    )
    parser.add_argument("--workdir", type=Path, default=None)
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--timeout", type=int, default=boot.LOAD_TIMEOUT_S)
    return parser


def scenario_names(choice: str) -> list[str]:
    return list(scenarios.SCENARIOS) if choice == "all" else [choice]


DASHBOARD_JSON_NAME = "alpha-ems-dashboard.json"


def add_dashboard_export(result: RestartResult, out_dir: Path) -> None:
    """Add the ``dashboard_export`` check and write the dashboard JSON to out_dir.

    Fails when ``docs/dashboards/alpha-ems.yaml`` is out of date.
    """
    try:
        from scripts import export_dashboard

        target = export_dashboard.write_json(Path(out_dir) / DASHBOARD_JSON_NAME)
        current = export_dashboard.is_current()
    except Exception as err:
        result.add("dashboard_export", False, f"{type(err).__name__}: {err}")
        return
    if current:
        result.add("dashboard_export", True, f"dashboard JSON written to {target.name}")
    else:
        result.add(
            "dashboard_export",
            False,
            "docs/dashboards/alpha-ems.yaml is out of date; "
            "run scripts/export_dashboard.py",
        )


def run_scenario(name: str, args: argparse.Namespace) -> RestartResult:
    result = RestartResult(name, args.ha_version, integration_version())
    try:
        scenarios.SCENARIOS[name].run(result, args)
    except Exception as err:  # the JSON is written even when the harness breaks
        result.add("harness", False, f"{type(err).__name__}: {err}")
    add_dashboard_export(result, args.out.parent)
    return result


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    results = [run_scenario(name, args) for name in scenario_names(args.scenario)]
    document = {
        "schema": SCHEMA_VERSION,
        "ok": all(result.ok for result in results),
        "results": [result.as_dict() for result in results],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n")
    print(json.dumps(document, sort_keys=True))
    return 0 if document["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
