"""The financial release validation document points at real tests and scripts."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "ems-ng" / "FINANCIAL_RELEASE_VALIDATION.md"
README = ROOT / "docs" / "ems-ng" / "README.md"
BLOCK_RE = re.compile(r"^```release-validation-steps\n(.*?)^```", re.S | re.M)
REQUIRED = {
    "evidence-review",
    "sign-and-type",
    "net-metering",
    "replay-harness",
    "dashboard-verify",
}


def _steps(text: str) -> list[tuple[str, str, list[str]]]:
    match = BLOCK_RE.search(text)
    assert match, "the document has no release-validation-steps block"
    steps = []
    for line in match.group(1).splitlines():
        if not line.strip():
            continue
        step_id, status, paths = (part.strip() for part in line.split("|"))
        steps.append((step_id, status, [p.strip() for p in paths.split(",")]))
    assert steps, "the release-validation-steps block is empty"
    return steps


def _problems(text: str) -> list[str]:
    found = []
    for step_id, status, paths in _steps(text):
        if status not in ("built", "planned"):
            found.append(f"{step_id}: status {status!r} is neither built nor planned")
        elif status == "built":
            found += [
                f"{step_id}: {p} does not exist"
                for p in paths
                if not (ROOT / p).is_file()
            ]
    return found


def test_every_built_step_references_existing_paths():
    assert _problems(DOC.read_text(encoding="utf-8")) == []


def test_a_missing_path_on_a_built_step_is_detected():
    text = DOC.read_text(encoding="utf-8")
    mutated = text.replace(
        "tests/ems/test_registry_sign_and_type.py", "tests/ems/test_gone.py", 1
    )
    assert mutated != text
    assert _problems(mutated) == [
        "sign-and-type: tests/ems/test_gone.py does not exist"
    ]


def test_planned_steps_may_reference_missing_paths():
    text = DOC.read_text(encoding="utf-8")
    planned = [s for s in _steps(text) if s[1] == "planned"]
    assert planned
    assert any(not (ROOT / p).exists() for _, _, paths in planned for p in paths)


def test_the_document_has_the_five_steps_and_a_sign_off_table():
    text = DOC.read_text(encoding="utf-8")
    assert {step_id for step_id, _, _ in _steps(text)} >= REQUIRED
    assert len(re.findall(r"^### [1-5]\. ", text, re.M)) == 5
    assert "## Sign-off" in text
    assert "Result (pass / fail)" in text


def test_the_document_names_no_private_data():
    text = DOC.read_text(encoding="utf-8")
    assert "stays outside the repository" in text
    assert "@" not in text


@pytest.mark.parametrize("name", ["FINANCIAL_RELEASE_VALIDATION.md"])
def test_the_readme_links_the_document(name: str):
    assert name in README.read_text(encoding="utf-8")
