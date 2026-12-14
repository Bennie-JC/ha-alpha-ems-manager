"""Programme health: run tests/ems and the guard list, one summary per part.

Usage: python scripts/programme_health.py [--restart-result <result.json>]

Runs all of ``tests/ems`` and every entry of ``tests/guard_tests.txt`` without
stopping at the first failure. With ``--restart-result`` the restart-cycle
result JSON (scripts/restart_cycle/result.py) is one more part: a missing,
malformed or failing file is a fail. Exits non-zero if any part fails.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUARD_LIST = ROOT / "tests" / "guard_tests.txt"
EMS_TESTS = "tests/ems"
# Helper module without test functions: not a test module, never run.
EXCLUDED = ("tests/planning_sensor_registry.py",)
XDIST_WORKERS = "4"
# The tests above cannot see a live installation: name the post-install check.
NEXT_STEP_NOTE = (
    "after install/restart: python scripts/verify_dashboard_entities.py "
    "<states.json> [--prefix P] (every dashboard entity exists, none unexplained "
    "unknown)"
)


def build_commands(guard_text: str) -> list[list[str]]:
    """Return the pytest argument lists: tests/ems first, then each guard entry."""
    commands: list[list[str]] = [[EMS_TESTS]]
    seen: set[str] = {EMS_TESTS}
    for raw in guard_text.splitlines():
        entry = raw.strip()
        if not entry or entry.startswith("#") or entry in EXCLUDED:
            continue
        if entry in seen:
            continue
        seen.add(entry)
        commands.append([entry])
    return commands


def _pytest_prefix() -> list[str]:
    prefix = [sys.executable, "-m", "pytest", "-q"]
    if importlib.util.find_spec("xdist") is not None:
        prefix += ["-n", XDIST_WORKERS]
    return prefix


def restart_result_ok(path: Path) -> bool:
    """True when the file is a restart-cycle result that passed.

    Needs a JSON object with a scenario, at least one check, every check ``ok``
    and ``ok: true``. A missing, unreadable or malformed file is a fail.
    """
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict) or data.get("ok") is not True:
        return False
    checks = data.get("checks")
    if not isinstance(data.get("scenario"), str) or not isinstance(checks, list):
        return False
    return bool(checks) and all(
        isinstance(c, dict) and c.get("ok") is True for c in checks
    )


def run_parts(
    commands: Sequence[Sequence[str]],
    runner: Callable[[list[str]], int],
    prefix: Sequence[str],
    restart_result: Path | None = None,
) -> int:
    """Run every part, print one line each and a final verdict; return exit code."""
    failed = False
    for args in commands:
        code = runner([*prefix, *args])
        print(f"{'pass' if code == 0 else 'fail'}: {' '.join(args)} (exit {code})")
        failed = failed or code != 0
    if restart_result is not None:
        restart_ok = restart_result_ok(restart_result)
        print(f"{'pass' if restart_ok else 'fail'}: restart cycle")
        failed = failed or not restart_ok
    print(NEXT_STEP_NOTE)
    print(f"programme health: {'fail' if failed else 'pass'}")
    return 1 if failed else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run tests/ems and the guard tests; exit non-zero on any failure."
    )
    parser.add_argument(
        "--restart-result",
        type=Path,
        default=None,
        help="restart-cycle result JSON; counted as one more part (absent: skipped)",
    )
    args = parser.parse_args(argv)
    commands = build_commands(GUARD_LIST.read_text(encoding="utf-8"))
    return run_parts(
        commands,
        lambda cmd: subprocess.run(cmd, cwd=ROOT, check=False).returncode,
        _pytest_prefix(),
        args.restart_result,
    )


if __name__ == "__main__":
    sys.exit(main())
