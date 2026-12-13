"""Guards for the emergency power handbook pages (EN and NL)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.test_outage_privacy_guard import scan_text

ROOT = Path(__file__).resolve().parents[1]
EN = ROOT / "docs" / "en" / "emergency-power.md"
NL = ROOT / "docs" / "nl" / "emergency-power.md"

STEP3_EN = (
    "The team runs the private simulation on the real history via the "
    "read-only route; the director only approves the outcome."
)
STEP3_NL = (
    "Het team draait de private simulatie op de echte historie via de "
    "alleen-lezen route; de directeur keurt alleen de uitkomst goed."
)


def _headings(path: Path) -> list[int]:
    """Heading levels in order, ignoring fenced code blocks."""
    levels: list[int] = []
    fenced = False
    for line in path.read_text().splitlines():
        if line.startswith("```"):
            fenced = not fenced
        elif not fenced and (m := re.match(r"(#{1,6}) \S", line)):
            levels.append(len(m.group(1)))
    return levels


def test_both_pages_exist() -> None:
    assert EN.is_file()
    assert NL.is_file()


def test_heading_structure_is_identical() -> None:
    en, nl = _headings(EN), _headings(NL)
    assert len(en) >= 8
    assert en == nl


def test_step_3_is_in_both_languages() -> None:
    assert f"3. {STEP3_EN}" in EN.read_text()
    assert f"3. {STEP3_NL}" in NL.read_text()


def test_pages_are_linked_from_both_readmes() -> None:
    for lang in ("en", "nl"):
        readme = (ROOT / "docs" / lang / "README.md").read_text()
        assert "(emergency-power.md)" in readme


# Questions about the installation hardware belong in the private report only.
FORBIDDEN_TERMS = re.compile(r"manufacturer|firmware|serial number|fabrikant", re.I)


def _forbidden_terms(text: str) -> list[str]:
    return sorted({m.group(0).lower() for m in FORBIDDEN_TERMS.finditer(text)})


@pytest.mark.parametrize("page", [EN, NL], ids=["en", "nl"])
def test_pages_pass_the_privacy_guard_and_have_no_forbidden_terms(page: Path) -> None:
    text = page.read_text()
    assert scan_text(text) == []
    assert _forbidden_terms(text) == []


@pytest.mark.parametrize(
    "text",
    ["Ask the Manufacturer", "firmware version", "Serial Number", "de fabrikant"],
)
def test_forbidden_terms_are_flagged(text: str) -> None:
    assert _forbidden_terms(text)
    assert scan_text("sensor.real_house_meter")
