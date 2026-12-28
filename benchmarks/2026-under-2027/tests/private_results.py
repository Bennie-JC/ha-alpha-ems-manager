"""Test helpers: the private run results (kept outside git) and their manifest.

The per-group year results (``reference.json``, ``s3.json``, ``joint.json``, ...)
hold aggregates derived from the household's meter data, so they are not in the
public repository. ``results/MANIFEST.md`` records the sha256 of every such file
instead of its content. Tests that need a private file read it from
``BENCH_PRIVATE_RESULTS`` (a directory with the same layout as ``results/``) or,
when that is unset, from the git-ignored copy in ``results/``, and skip when the
file is absent. When a private file is present, its bytes must match the
manifest. A plain module, not a conftest: the documented commands run pytest
with ``--noconftest``.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parents[1]
REPO = BASE.parents[1]
RESULTS = BASE / "results"
MANIFEST = RESULTS / "MANIFEST.md"
ENV_VAR = "BENCH_PRIVATE_RESULTS"

_ROW = re.compile(r"^\| `(?P<rel>[^`]+)` \| `(?P<sha>[0-9a-f]{64})` \|")


def private_dir() -> Path:
    """Directory that holds the private result files (``results/`` layout)."""
    env = os.environ.get(ENV_VAR)
    return Path(env) if env else RESULTS


def manifest() -> dict[str, str]:
    """``{relative path under results/: sha256}`` of the private result files."""
    rows = {}
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        m = _ROW.match(line)
        if m:
            rows[m["rel"]] = m["sha"]
    return rows


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def path(rel: str) -> Path:
    """Path of a private result file; skips the test when it is absent.

    A present file must be the one the manifest records (same bytes).
    """
    pinned = manifest().get(rel)
    assert pinned is not None, f"{rel} is not listed in results/MANIFEST.md"
    p = private_dir() / rel
    if not p.is_file():
        pytest.skip(
            f"private result {rel} is not in git; set {ENV_VAR} to run this test"
        )
    assert sha256(p) == pinned, f"{rel} differs from results/MANIFEST.md"
    return p


def results_dir(*rels: str) -> Path:
    """Private results directory after checking that every ``rels`` file is there."""
    for rel in rels:
        path(rel)
    return private_dir()


def benchmark_commits_touching(prefix: str = "custom_components") -> list[str]:
    """Commits that change the benchmark folder and also touch ``prefix``.

    The benchmark is a test branch on top of a release line: its own commits are
    the ones that touch ``benchmarks/2026-under-2027``. None of them may change
    the integration, whatever the line itself changed against main.
    """
    rel = BASE.relative_to(REPO).as_posix()
    log = subprocess.run(
        ["git", "log", "--format=%H", "--", rel],
        cwd=REPO,
        capture_output=True,
        text=True,
    )
    if log.returncode:
        pytest.skip("not a git checkout")
    bad = []
    for sha in log.stdout.split():
        files = subprocess.run(
            ["git", "diff-tree", "--no-commit-id", "--name-only", "-r", sha],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()
        if any(f.startswith(prefix + "/") for f in files):
            bad.append(sha)
    return bad
