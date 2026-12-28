"""Repository privacy guard (public repo): no private installation data in git.

Scans the whole tracked tree (``git ls-files``) and fails when
1. a tracked ``calibration*.json`` is not an ``*.example.json``;
2. a tracked file contains the prefix of the private input folder names;
3. a tracked file under any ``results/`` directory contains a raw run-result key,
   unless it sits under an allow-listed, already-reviewed result set.

Calibration and private inputs are read at runtime from outside the repo.
"""

from __future__ import annotations

import fnmatch
import subprocess
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent

# Built from parts so this file does not contain the marker itself.
PRIVATE_INPUT_MARKER = "ha-snap" + "shot-2"

RESULT_KEYS = (
    "import_kwh",
    "export_kwh",
    "battery_loss_kwh",
    "start_soc_kwh",
    "end_soc_kwh",
    "min_soc_kwh",
)

# Already-reviewed public result sets that may carry the raw result keys.
# Entries are directory prefixes (POSIX, relative to the repo root).
RESULTS_ALLOWLIST = (
    # Simulation sweeps of the twin (synthetic and public-price scenarios),
    # reviewed before this guard existed. New result sets are NOT covered.
    "experiments/twin/results/",
)


def tracked_files(root: Path = ROOT) -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True
    ).stdout
    return [p.decode() for p in out.split(b"\0") if p]


def _read(root: Path, rel: str) -> str | None:
    path = root / rel
    if not path.is_file():  # deleted in the work tree, symlink to a dir, submodule
        return None
    try:
        return path.read_bytes().decode("utf-8", errors="ignore")
    except OSError:
        return None


def calibration_violations(files: list[str]) -> list[str]:
    bad = []
    for rel in files:
        name = PurePosixPath(rel).name
        if fnmatch.fnmatchcase(name, "calibration*.json") and not name.endswith(
            ".example.json"
        ):
            bad.append(rel)
    return bad


def private_input_violations(root: Path, files: list[str]) -> list[str]:
    return [rel for rel in files if PRIVATE_INPUT_MARKER in (_read(root, rel) or "")]


def results_violations(
    root: Path, files: list[str], allowlist: tuple[str, ...] = RESULTS_ALLOWLIST
) -> list[str]:
    bad = []
    for rel in files:
        if "results" not in PurePosixPath(rel).parts[:-1]:
            continue
        if any(rel.startswith(prefix) for prefix in allowlist):
            continue
        text = _read(root, rel) or ""
        if any(key in text for key in RESULT_KEYS):
            bad.append(rel)
    return bad


def test_no_private_calibration_file_is_tracked() -> None:
    assert calibration_violations(tracked_files()) == []


def test_no_private_input_folder_name_is_tracked() -> None:
    assert private_input_violations(ROOT, tracked_files()) == []


def test_no_raw_run_results_are_tracked_outside_the_allowlist() -> None:
    assert results_violations(ROOT, tracked_files()) == []


def test_allowlist_points_at_existing_directories() -> None:
    for prefix in RESULTS_ALLOWLIST:
        assert prefix.endswith("/")
        assert (ROOT / prefix).is_dir(), prefix


# Mutation checks: the guards must fire on a planted violation.


def test_calibration_guard_fires_and_spares_examples() -> None:
    files = [
        "benchmarks/x/config/calibration.2026.json",
        "calibration.json",
        "a/calibration.example.json",
        "a/calibration.py",
        "a/notcalibration.json",
    ]
    assert calibration_violations(files) == [
        "benchmarks/x/config/calibration.2026.json",
        "calibration.json",
    ]


def test_private_input_guard_fires(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text(f"see {PRIVATE_INPUT_MARKER}026-01 here")
    (tmp_path / "b.md").write_text("clean")
    assert private_input_violations(tmp_path, ["a.md", "b.md", "gone.md"]) == ["a.md"]


def test_results_guard_fires_everywhere_but_the_allowlist(tmp_path: Path) -> None:
    files = {
        "benchmarks/y/results/run.json": '{"import_kwh": 1}',
        "results/run.csv": "a,end_soc_kwh\n",
        "benchmarks/y/results/clean.json": '{"total": 1}',
        "benchmarks/y/other/run.json": '{"import_kwh": 1}',
        "allowed/results/run.json": '{"export_kwh": 1}',
    }
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    assert results_violations(tmp_path, list(files), allowlist=("allowed/",)) == [
        "benchmarks/y/results/run.json",
        "results/run.csv",
    ]
    assert len(results_violations(tmp_path, list(files), allowlist=())) == 3
