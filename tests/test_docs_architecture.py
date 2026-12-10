"""Pin the key statements of the licence and provenance section."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

DOC = Path(__file__).resolve().parent.parent / "docs" / "EMS_NG_ARCHITECTURE.md"
HEADING = "## 8. Licence and provenance"
REQUIRED = ("MIT", "Apache-2.0", "OpenEMS", "AGPL", "Predbat", "attribution")


def extract_section(text: str) -> str:
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(HEADING))
    end = next(
        (i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")),
        len(lines),
    )
    return "\n".join(lines[start:end])


def check_section(text: str) -> list[str]:
    if HEADING not in text:
        return ["heading missing"]
    section = extract_section(text)
    problems = [f"missing {s}" for s in REQUIRED if s not in section]
    if re.search(r"#\d+", section):
        problems.append("issue reference")
    if re.search(r"\bP-\d+", section):
        problems.append("proposal key")
    if re.search(r"(?<![0-9A-Za-z])[0-9a-f]{8}(?![0-9A-Za-z])", section):
        problems.append("lesson id")
    return problems


@pytest.fixture(scope="module")
def text() -> str:
    return DOC.read_text(encoding="utf-8")


def test_section_is_valid(text):
    assert check_section(text) == []


def test_section_is_last_numbered_section(text):
    numbers = re.findall(r"^## (\d+)\.", text, re.MULTILINE)
    assert numbers[-1] == "8"


@pytest.mark.parametrize("needle", REQUIRED)
def test_removing_a_required_string_fails(text, needle):
    start = text.index(HEADING)
    broken = text[:start] + text[start:].replace(needle, "xxx")
    assert f"missing {needle}" in check_section(broken)


def test_missing_heading_fails(text):
    assert check_section(text.replace(HEADING, "## 8. Other")) == ["heading missing"]


@pytest.mark.parametrize("ref", ["see #164", "P-097", "lesson 2864fe79"])
def test_internal_ids_fail(text, ref):
    assert check_section(text + "\n" + ref + "\n") != []
