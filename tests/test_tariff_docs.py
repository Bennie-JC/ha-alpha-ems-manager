"""The export floor docs stay hedged: no legal claim, and they name the date."""

from __future__ import annotations

from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "docs"


def _section(path: Path, heading: str, end: str) -> str:
    text = path.read_text(encoding="utf-8")
    start = text.index(heading)
    return text[start : text.index(end, start)]


def test_economics_doc_floor_wording() -> None:
    en = _section(
        DOCS / "en" / "economics.md",
        "## Export price floor and feed-in fee",
        "## Further reading",
    )
    assert "50%" in en
    assert "need a date" in en
    assert "legally required" not in en
    nl = _section(
        DOCS / "nl" / "economics.md",
        "## Ondergrens voor de terugleverprijs en terugleverkosten",
        "## Verder lezen",
    )
    assert "50%" in nl
    assert "hebben een datum nodig" in nl
    assert "wettelijk verplicht" not in nl


def test_price_source_docs_state_terms_and_token_field() -> None:
    for lang, heading, end in (
        ("en", "## Price sources: terms of use", "## Further reading"),
        ("nl", "## Prijsbronnen: gebruiksvoorwaarden", "## Verder lezen"),
    ):
        text = _section(DOCS / lang / "economics.md", heading, end)
        for needle in (
            "Fraunhofer ISE",
            "CC BY 4.0",
            "12:00",
            "entsoe_token",
            "own_price_source_order",
        ):
            assert needle in text, (lang, needle)
