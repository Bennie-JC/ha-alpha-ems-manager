"""Map the paths changed in a pull request to the checks and tests to run.

Usage:
    python scripts/ems_impact.py origin/agent/ems-next-generation

Prints ``code``, ``twin`` and ``tests`` to ``$GITHUB_OUTPUT`` when set,
otherwise a JSON object to stdout. ``tests`` is a space-separated list of
test files that exist; files that do not exist are never selected.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path, PurePosixPath

COMPONENT = "custom_components/alpha_ems_manager"
EMS_PREFIX = f"{COMPONENT}/ems/"
TWIN_PREFIX = "experiments/twin/"
OPTIMIZER_PREFIX = f"{EMS_PREFIX}optimizer/"
FALLBACK_TEST = "tests/test_metadata.py"


def changed_files(base: str, root: Path) -> list[str]:
    """Return paths changed between the merge base of ``base`` and HEAD."""
    out = subprocess.run(
        ["git", "diff", "--name-only", f"{base}...HEAD"],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return [line for line in out.splitlines() if line]


def is_code(path: str) -> bool:
    """True for anything outside docs/, markdown files and experiments/twin/."""
    return not (
        path.startswith("docs/") or path.endswith(".md") or path.startswith(TWIN_PREFIX)
    )


def is_twin(path: str) -> bool:
    """True for paths that affect the twin experiment."""
    return path.startswith((TWIN_PREFIX, OPTIMIZER_PREFIX))


def _glob(root: Path, directory: str, pattern: str) -> list[str]:
    base = root / directory
    if not base.is_dir():
        return []
    return sorted(f"{directory}/{p.name}" for p in base.glob(pattern) if p.is_file())


def tests_for(path: str, root: Path) -> list[str]:
    """Existing test files that cover one changed path."""
    if path.startswith("tests/") and path.endswith(".py"):
        return [path] if (root / path).is_file() else []
    if path.startswith(EMS_PREFIX):
        parts = PurePosixPath(path[len(EMS_PREFIX) :]).parts
        if len(parts) > 1:
            return _glob(root, "tests/ems", f"test_{parts[0]}*.py")
        return []
    if path.startswith(f"{COMPONENT}/") and path.endswith(".py"):
        stem = PurePosixPath(path).stem
        return _glob(root, "tests", f"test_{stem}*.py")
    return []


def impact(files: list[str], root: Path) -> dict[str, object]:
    """Compute the outputs for a list of changed paths."""
    code = any(is_code(f) for f in files)
    twin = any(is_twin(f) for f in files)
    selected: set[str] = set()
    for f in files:
        selected.update(tests_for(f, root))
    if not selected and code and (root / FALLBACK_TEST).is_file():
        selected.add(FALLBACK_TEST)
    return {"code": code, "twin": twin, "tests": sorted(selected)}


def render(result: dict[str, object]) -> list[str]:
    """Format the result as ``key=value`` lines for $GITHUB_OUTPUT."""
    return [
        f"code={'true' if result['code'] else 'false'}",
        f"twin={'true' if result['twin'] else 'false'}",
        f"tests={' '.join(result['tests'])}",  # type: ignore[arg-type]
    ]


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    root = Path.cwd()
    result = impact(changed_files(argv[1], root), root)
    target = os.environ.get("GITHUB_OUTPUT")
    if target:
        with open(target, "a", encoding="utf-8") as fh:
            fh.write("\n".join(render(result)) + "\n")
    else:
        print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
