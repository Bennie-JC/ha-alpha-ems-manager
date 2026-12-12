"""Every ``tests/...py`` path named under ``tools/`` must exist.

The mutation tables once pointed at test files deleted with the DP planner, and the
runner then counted a missing test as a killed mutation. This guard fails on a stale
path instead.
"""

from __future__ import annotations

import importlib.util
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
PATH_RE = re.compile(r"\btests/[A-Za-z0-9_./]+?\.py\b")


def _scanned() -> list[pathlib.Path]:
    return sorted(TOOLS.rglob("*.py")) + sorted(TOOLS.rglob("shards.json"))


def missing_paths(files: list[pathlib.Path]) -> list[str]:
    """Return ``file: path`` for every named test path that does not exist."""
    out = []
    for f in files:
        for rel in sorted(set(PATH_RE.findall(f.read_text(encoding="utf-8")))):
            if ".." in rel:
                continue
            if not (ROOT / rel).is_file():
                out.append(f"{f.name}: {rel}")
    return out


def test_scan_covers_the_mutation_tables_and_shards():
    names = {f.name for f in _scanned()}
    assert {"run.py", "b44.py", "shards.json"} <= names


def test_every_test_path_named_in_tools_exists():
    assert missing_paths(_scanned()) == []


def test_the_guard_notices_a_missing_path(tmp_path):
    f = tmp_path / "t.py"
    f.write_text('X = "tests/test_does_not_exist_anywhere.py::t"\n')
    assert missing_paths([f]) == ["t.py: tests/test_does_not_exist_anywhere.py"]


def test_every_table_is_listed_and_every_listed_table_exists():
    spec = importlib.util.spec_from_file_location(
        "mutation_run", TOOLS / "mutation" / "run.py"
    )
    run = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(run)
    files = {p.stem for p in (TOOLS / "mutation").glob("b[0-9]*.py")}
    assert files == set(run.TABLES)
