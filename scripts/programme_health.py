"""Programme health: run tests/ems and the guard list, one summary per part.

Usage: python scripts/programme_health.py

Runs all of ``tests/ems`` and every entry of ``tests/guard_tests.txt`` without
stopping at the first failure. Exits non-zero if any part fails.
"""

from __future__ import annotations

import argparse
import importlib.util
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


def run_parts(
    commands: Sequence[Sequence[str]],
    runner: Callable[[list[str]], int],
    prefix: Sequence[str],
) -> int:
    """Run every part, print one line each and a final verdict; return exit code."""
    failed = False
    for args in commands:
        code = runner([*prefix, *args])
        print(f"{'pass' if code == 0 else 'fail'}: {' '.join(args)} (exit {code})")
        failed = failed or code != 0
    print(NEXT_STEP_NOTE)
    print(f"programme health: {'fail' if failed else 'pass'}")
    return 1 if failed else 0


def main(argv: Sequence[str] | None = None) -> int:
    argparse.ArgumentParser(
        description="Run tests/ems and the guard tests; exit non-zero on any failure."
    ).parse_args(argv)
    commands = build_commands(GUARD_LIST.read_text(encoding="utf-8"))
    return run_parts(
        commands,
        lambda cmd: subprocess.run(cmd, cwd=ROOT, check=False).returncode,
        _pytest_prefix(),
    )


if __name__ == "__main__":
    sys.exit(main())
