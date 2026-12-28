"""Strict privacy guard for ``results/`` (public repository, lesson fd8e09e5).

Every tracked file under any ``results/`` folder of this benchmark is checked:
1. no tracked ``.py`` file sits under ``results/`` (runner scripts live in
   ``runners/``);
2. no tracked file under ``results/`` contains a raw result key or a learned
   installation value, whatever its type (no exception for ``.py`` or ``.md``).

The private run results are listed in ``results/MANIFEST.md`` by sha256 only.
"""

from __future__ import annotations

import subprocess
from pathlib import Path, PurePosixPath

import pytest

BASE = Path(__file__).resolve().parents[1]

# The keys of the repository guard (tests/test_repo_privacy_guard.py) plus more
# raw energy and end-state keys of the runners' outputs.
RESULT_KEYS = (
    "import_kwh",
    "export_kwh",
    "battery_loss_kwh",
    "start_soc_kwh",
    "end_soc_kwh",
    "min_soc_kwh",
    "max_soc_kwh",
    "soc_kwh",
    "end_soc_target_kwh",
    "residual_kwh",
    "charge_kwh",
    "discharge_kwh",
    "house_load_kwh",
    "pv_kwh",
    "load_kwh",
    "capacity_kwh",
)

# Learned values of the installation, built from parts so this file does not
# contain them itself (round-trip efficiency and its loss share).
LEARNED_VALUES = tuple(
    sep.join(parts) for parts in (("0", "9428"), ("0", "04276")) for sep in (".", ",")
)


def tracked_files(base: Path = BASE) -> list[str]:
    """Tracked files below ``base``, relative to ``base`` (POSIX)."""
    out = subprocess.run(
        ["git", "ls-files", "-z", "--", "."],
        cwd=base,
        capture_output=True,
        check=True,
    ).stdout
    return [p.decode() for p in out.split(b"\0") if p]


def _under_results(rel: str) -> bool:
    return "results" in PurePosixPath(rel).parts[:-1]


def python_under_results(files: list[str]) -> list[str]:
    return [rel for rel in files if _under_results(rel) and rel.endswith(".py")]


def key_violations(base: Path, files: list[str]) -> list[str]:
    bad = []
    for rel in files:
        if not _under_results(rel):
            continue
        path = base / rel
        if not path.is_file():
            continue
        text = path.read_bytes().decode("utf-8", errors="ignore")
        if any(key in text for key in RESULT_KEYS + LEARNED_VALUES):
            bad.append(rel)
    return bad


def test_the_benchmark_has_tracked_results():
    files = tracked_files()
    assert any(_under_results(rel) for rel in files)
    assert "results/MANIFEST.md" in files


def test_no_python_file_is_tracked_under_results():
    assert python_under_results(tracked_files()) == []


def test_no_tracked_file_under_results_holds_a_result_key():
    assert key_violations(BASE, tracked_files()) == []


def test_the_runners_live_in_runners():
    files = tracked_files()
    for name in ("run_joint.py", "run_continuous_planner.py", "run_variants.py"):
        assert f"runners/{name}" in files, name


def test_keys_cover_the_repository_guard():
    """Never weaker than the repository-wide guard."""
    text = (BASE.parents[1] / "tests" / "test_repo_privacy_guard.py").read_text()
    start = text.index("RESULT_KEYS = (")
    block = text[start : text.index(")", start)]
    repo_keys = {line.strip().strip(",").strip('"') for line in block.splitlines()[1:]}
    repo_keys.discard("")
    assert repo_keys
    assert repo_keys <= set(RESULT_KEYS)


# Mutation checks: the guards must fire on planted violations.


@pytest.mark.parametrize(
    "rel",
    [
        "results/run_joint.py",
        "results/sub/helper.py",
        "results/breakdown/x.py",
    ],
)
def test_python_guard_fires_on_any_py_under_results(rel):
    assert python_under_results([rel, "runners/run_joint.py", "scripts/a.py"]) == [rel]


def test_key_guard_fires_in_every_file_type(tmp_path):
    planted = {
        "results/a.json": '{"end_soc_kwh": 1}',
        "results/b.md": "| soc_kwh |",
        "results/c.py": "x = row['import_kwh']",
        "results/d.txt": "efficiency " + LEARNED_VALUES[0],
        "results/sub/e.csv": "eta;" + LEARNED_VALUES[3],
        "results/clean.md": "Total 827.42 EUR",
        "runners/f.py": "x = row['import_kwh']",
    }
    for rel, text in planted.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    assert key_violations(tmp_path, list(planted)) == [
        "results/a.json",
        "results/b.md",
        "results/c.py",
        "results/d.txt",
        "results/sub/e.csv",
    ]


def test_a_runner_moved_back_under_results_fails_both_checks():
    """The real runner text trips the key guard, its path the ``.py`` guard."""
    rel = "results/run_joint.py"
    text = (BASE / "runners" / "run_joint.py").read_text()
    assert any(key in text for key in RESULT_KEYS)
    assert python_under_results([rel]) == [rel]
