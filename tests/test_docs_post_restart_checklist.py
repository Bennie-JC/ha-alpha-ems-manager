"""The post-restart checklist keeps its sections, bound and product keys."""

from __future__ import annotations

import re
from pathlib import Path

from scripts.restart_cycle.checks import PLAN_CYCLE_BOUND

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "custom_components" / "alpha_ems_manager"
DOC = ROOT / "docs" / "ems-ng" / "POST_RESTART_CHECKLIST.md"
READINESS = ROOT / "docs" / "ems-ng" / "RELEASE_READINESS.md"
SECTIONS = (
    "Scope",
    "Plan cycles bound",
    "Entities",
    "Statuses",
    "Repair notices",
    "Log",
    "Evidence",
    "Fix-and-rerun rule",
)
TOKEN_RE = re.compile(r"`([a-z][a-z0-9]*(?:_[a-z0-9]+)+)`")
BOUND_RE = re.compile(r"^Plan cycle bound: (\d+)$", re.M)
ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _text() -> str:
    return DOC.read_text(encoding="utf-8")


def test_document_has_the_sections() -> None:
    headings = re.findall(r"^## (.+)$", _text(), re.M)
    for section in SECTIONS:
        assert any(h.startswith(section) for h in headings), section


def test_bound_equals_the_restart_cycle_constant() -> None:
    found = BOUND_RE.findall(_text())
    assert len(found) == 1
    assert int(found[0]) == PLAN_CYCLE_BOUND


def test_every_key_is_a_string_literal_in_the_package() -> None:
    tokens = set(TOKEN_RE.findall(_text()))
    assert tokens, "the document names no product keys"
    source = "\n".join(p.read_text(encoding="utf-8") for p in PACKAGE.rglob("*.py"))
    missing = sorted(
        t for t in tokens if f'"{t}"' not in source and f"'{t}'" not in source
    )
    assert not missing, f"keys not found in the package: {missing}"


def test_document_has_no_iso_date() -> None:
    assert not ISO_DATE_RE.search(_text())


def test_release_readiness_links_the_checklist() -> None:
    text = READINESS.read_text(encoding="utf-8")
    assert "passes after a full ha restart" in text.lower()
    assert "(POST_RESTART_CHECKLIST.md)" in text
