"""Release guard: apply the benchmark regression gate to the release PR.

Runs the gate (`scripts/benchmark_gate.py`) when the release version has both
release notes and a history row; skips with a reason in every other case. A
`blocked` figure fails the test. Shadow mode: no workflow change, the gate only
reports through this test.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "benchmark_gate", ROOT / "scripts/benchmark_gate.py"
)
bg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bg)
bt = bg.bt
bf = bg.bf

MANIFEST = ROOT / "custom_components/alpha_ems_manager/manifest.json"
NOTES_DIR = ROOT / "docs/ems-ng"
HISTORY = ROOT / "benchmarks/fixed-2026/history.jsonl"


class Skip(Exception):
    """The gate does not apply; the message is the skip reason."""


def release_blocked(
    manifest: Path = MANIFEST,
    notes_dir: Path = NOTES_DIR,
    history: Path = HISTORY,
    thresholds_path: Path = bg.THRESHOLDS_PATH,
) -> list[str]:
    """Blocked figures of the release version; raises Skip when not applicable."""
    version = json.loads(manifest.read_text(encoding="utf-8"))["version"]
    notes = notes_dir / f"RELEASE_NOTES_{version}.md"
    if not notes.is_file():
        raise Skip(f"no release notes file {notes.name} for version {version}")
    rows = bt.load_history(history) if history.is_file() else []
    cur = next((r for r in reversed(rows) if r.get("version") == version), None)
    if cur is None:
        raise Skip(f"no benchmark history row with version {version}")
    prev = bt.previous_row(rows, version)
    if prev is None:
        raise Skip(f"no comparable previous history row for version {version}")
    result = bg.evaluate(
        prev,
        cur,
        bg.load_thresholds(thresholds_path),
        notes.read_text(encoding="utf-8"),
    )
    return result["blocked"]


def test_release_benchmark_gate_has_no_blocked_figure():
    try:
        blocked = release_blocked()
    except Skip as reason:
        pytest.skip(str(reason))
    assert not blocked, (
        "benchmark gate blocked figures without a "
        "'Benchmark: <figure> accepted <reason>' line in the release notes: "
        + ", ".join(blocked)
    )


# --- fixtures for the cases (synthetic rows, no household data) ---


def _row(version, eur, h="h1"):
    return {
        "version": version,
        "manifest_hash": h,
        "eur_per_year": {bf.PLANNER_NAME: eur},
    }


def _setup(tmp_path, *, rows, notes=None, version="9.9.9"):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"version": version}), encoding="utf-8")
    history = tmp_path / "history.jsonl"
    history.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    if notes is not None:
        (tmp_path / f"RELEASE_NOTES_{version}.md").write_text(notes, encoding="utf-8")
    return {"manifest": manifest, "notes_dir": tmp_path, "history": history}


ROWS = [_row("9.9.8", 1000.0), _row("9.9.9", 1200.0)]


def test_blocked_figure_without_mention_is_named(tmp_path):
    kwargs = _setup(tmp_path, rows=ROWS, notes="# Notes\n")
    assert release_blocked(**kwargs) == ["eur_per_year"]


def test_mention_line_clears_the_block(tmp_path):
    notes = "# Notes\nBenchmark: eur_per_year accepted new wear model\n"
    kwargs = _setup(tmp_path, rows=ROWS, notes=notes)
    assert release_blocked(**kwargs) == []


def test_no_row_for_the_version_skips(tmp_path):
    kwargs = _setup(tmp_path, rows=[_row("9.9.7", 1.0)], notes="# Notes\n")
    with pytest.raises(Skip, match=r"no benchmark history row with version 9\.9\.9"):
        release_blocked(**kwargs)


def test_missing_release_notes_skips(tmp_path):
    kwargs = _setup(tmp_path, rows=ROWS, notes=None)
    with pytest.raises(Skip, match="no release notes file"):
        release_blocked(**kwargs)


def test_no_previous_row_skips(tmp_path):
    kwargs = _setup(tmp_path, rows=[_row("9.9.9", 1.0)], notes="# Notes\n")
    with pytest.raises(Skip, match="no comparable previous"):
        release_blocked(**kwargs)
