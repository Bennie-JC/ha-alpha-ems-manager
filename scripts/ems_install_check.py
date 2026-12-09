"""Clean-install check: the manifest requirements must be enough on their own.

Usage (inside a fresh virtualenv that only holds the Home Assistant test stack):
    python scripts/ems_install_check.py

Reads ``requirements`` from the integration manifest, fails when an entry is
not an exact ``==`` pin or ``highspy`` is missing, fails when ``highspy`` is
already importable (the test stack would then mask a missing requirement),
installs exactly the manifest entries and proves ``import highspy`` works.
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

MANIFEST = (
    Path(__file__).resolve().parents[1]
    / "custom_components"
    / "alpha_ems_manager"
    / "manifest.json"
)
PACKAGE = "highspy"
PIN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*==[A-Za-z0-9][A-Za-z0-9._+!-]*$")
ALREADY_PROVIDED = (
    "highspy is already provided by the test stack; "
    "the clean-install check cannot prove the manifest requirement"
)


class InstallCheckError(Exception):
    """The clean-install check failed."""


def read_requirements(manifest: Path) -> list[str]:
    """Return the manifest requirements, validated as exact pins."""
    requirements = json.loads(manifest.read_text())["requirements"]
    for entry in requirements:
        if not PIN.match(entry):
            raise InstallCheckError(f"requirement is not an exact == pin: {entry}")
    names = {
        entry.split("==", 1)[0].lower().replace("_", "-") for entry in requirements
    }
    if PACKAGE not in names:
        raise InstallCheckError(f"manifest requirements do not list {PACKAGE}")
    return list(requirements)


def is_importable(name: str) -> bool:
    importlib.invalidate_caches()
    return importlib.util.find_spec(name) is not None


def pip_install(requirements: Sequence[str]) -> None:
    subprocess.run([sys.executable, "-m", "pip", "install", *requirements], check=True)


def run(
    manifest: Path = MANIFEST,
    *,
    importable: Callable[[str], bool] = is_importable,
    install: Callable[[Sequence[str]], None] = pip_install,
) -> None:
    requirements = read_requirements(manifest)
    if importable(PACKAGE):
        raise InstallCheckError(ALREADY_PROVIDED)
    install(requirements)
    if not importable(PACKAGE):
        raise InstallCheckError(f"{PACKAGE} is not importable after installing")


def main() -> int:
    try:
        run()
    except (InstallCheckError, subprocess.CalledProcessError) as err:
        print(f"install check failed: {err}", file=sys.stderr)
        return 1
    print("install check passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
