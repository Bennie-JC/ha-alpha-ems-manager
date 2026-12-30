"""The new-year 2027 checklist keeps its moments, keys and cited paths."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "custom_components" / "alpha_ems_manager"
DOC = ROOT / "docs" / "NEW_YEAR_2027_CHECKLIST.md"
MOMENTS = (
    "1. Pre-check on 31-12",
    "2. 22:00Z",
    "3. 22:45Z",
    "4. 23:00Z",
    "5. 23:15Z",
    "6. Morning of 1-1",
    "7. Day report",
)
TOKEN_RE = re.compile(r"`([a-z][a-z0-9]*(?:_[a-z0-9]+)+)`")
PATH_RE = re.compile(r"`((?:custom_components|tests)/[^`\s]+)`")
ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
PLACEHOLDER_RE = re.compile(r"<[A-Za-z][^>\n]*>|TODO-")


def _text() -> str:
    return DOC.read_text(encoding="utf-8")


def test_document_exists() -> None:
    assert DOC.is_file()


def test_document_has_the_seven_moments_in_order() -> None:
    headings = re.findall(r"^## (.+)$", _text(), re.M)
    found = [h for h in headings if h[:2] in {f"{i}." for i in range(1, 8)}]
    assert len(found) == len(MOMENTS)
    for heading, moment in zip(found, MOMENTS, strict=True):
        assert heading.startswith(moment), (heading, moment)


def test_every_key_is_a_string_literal_in_the_package() -> None:
    tokens = set(TOKEN_RE.findall(_text()))
    assert tokens, "the document names no product keys"
    source = "\n".join(p.read_text(encoding="utf-8") for p in PACKAGE.rglob("*.py"))
    missing = sorted(
        t for t in tokens if f'"{t}"' not in source and f"'{t}'" not in source
    )
    assert not missing, f"keys not found in the package: {missing}"


def test_every_cited_path_exists() -> None:
    paths = set(PATH_RE.findall(_text()))
    assert paths, "the document cites no paths"
    missing = sorted(p for p in paths if not (ROOT / p).exists())
    assert not missing, f"cited paths do not exist: {missing}"


def test_document_has_no_iso_date_and_no_placeholder() -> None:
    assert not ISO_DATE_RE.search(_text())
    assert not PLACEHOLDER_RE.search(_text())


def test_formula_names_both_tax_values_and_the_reduction() -> None:
    text = _text()
    assert "0.09161" in text and "0.08802" in text
    assert "never part of a per-kWh price" in text


ROW_RE = re.compile(r"^\|[^|\n]*\|\s*`(tests/[^`\s]+\.py)`\s*\|([^|\n]*)\|\s*$", re.M)
NAME_RE = re.compile(r"\btest_\w+")


def _missing_names(text: str, root: Path) -> list[str]:
    """Return 'file: name' for every table test name without a def in its file."""
    missing: list[str] = []
    for rel, cell in ROW_RE.findall(text):
        names = NAME_RE.findall(cell)
        if not names:
            continue
        path = root / rel
        source = path.read_text(encoding="utf-8") if path.is_file() else ""
        for name in names:
            if not re.search(
                rf"^\s*(?:async\s+)?def {re.escape(name)}\(", source, re.M
            ):
                missing.append(f"{rel}: {name}")
    return missing


def test_every_listed_test_name_exists_in_its_file() -> None:
    text = _text()
    assert len(ROW_RE.findall(text)) >= 39, "the coverage tables were not parsed"
    assert not _missing_names(text, ROOT)


def test_missing_names_reports_an_invented_name(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text(
        "def test_real() -> None:\n    pass\n\n"
        "async def test_async_real() -> None:\n    pass\n",
        encoding="utf-8",
    )
    doc = (
        "| Scenario | File | Tests |\n| --- | --- | --- |\n"
        "| X | `tests/test_a.py` | test_real, test_async_real, test_invented |\n"
        "| H3 | none | Gap: no test carries H3 |\n"
        "| Y | `tests/test_a.py` | Gap: nothing listed |\n"
    )
    assert _missing_names(doc, tmp_path) == ["tests/test_a.py: test_invented"]
    ok = doc.replace(", test_invented", "")
    assert _missing_names(ok, tmp_path) == []
