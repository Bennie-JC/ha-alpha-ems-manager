"""Guard: entities docs name plan_source and basis per planning sensor (#546)."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from .planning_sensor_registry import NO_PLAN_SOURCE, PLANNING_SENSORS

ROOT = Path(__file__).resolve().parents[1]
DOCS = (
    ("docs/en/entities.md", "## Plan and execution"),
    ("docs/nl/entities.md", "## Plan en uitvoering"),
)
NO_SOURCE_PHRASE = "no plan_source"


def _section(root: Path, rel: str, heading: str) -> str:
    text = (root / rel).read_text(encoding="utf-8")
    match = re.search(rf"^{re.escape(heading)}\s*$", text, re.M)
    assert match, f"{rel}: heading {heading!r} missing"
    rest = text[match.end() :]
    end = re.search(r"^## ", rest, re.M)
    return rest[: end.start()] if end else rest


def check_docs(root: Path) -> list[str]:
    """Return the problems found in the docs under ``root`` (empty when fine)."""
    problems: list[str] = []
    for rel, heading in DOCS:
        rows = [
            line
            for line in _section(root, rel, heading).splitlines()
            if line.lstrip().startswith("|")
        ]
        for key in PLANNING_SENSORS:
            needed = (
                (NO_SOURCE_PHRASE,)
                if key in NO_PLAN_SOURCE
                else ("plan_source", "basis")
            )
            if not any(
                f"`{key}`" in row and all(n in row for n in needed) for row in rows
            ):
                problems.append(f"{rel}: no table row for {key} with {needed}")
    return problems


def test_real_docs_cover_every_planning_sensor() -> None:
    assert check_docs(ROOT) == []


@pytest.mark.parametrize("copy_index", [0, 1])
def test_check_fails_when_a_key_is_stripped(tmp_path: Path, copy_index: int) -> None:
    for rel, _ in DOCS:
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, target)
    assert check_docs(tmp_path) == []
    rel, _ = DOCS[copy_index]
    key = "next_planned_action"
    path = tmp_path / rel
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    path.write_text(
        "".join(
            line for line in lines if not (line.startswith("|") and f"`{key}`" in line)
        ),
        encoding="utf-8",
    )
    problems = check_docs(tmp_path)
    assert problems and all(key in p and rel in p for p in problems)


def test_no_plan_source_key_needs_the_phrase(tmp_path: Path) -> None:
    for rel, _ in DOCS:
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, target)
    path = tmp_path / DOCS[0][0]
    path.write_text(
        path.read_text(encoding="utf-8").replace(NO_SOURCE_PHRASE, "x"),
        encoding="utf-8",
    )
    assert any("dynamic_battery_reserve" in p for p in check_docs(tmp_path))
