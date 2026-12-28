"""The export floor docs stay hedged: no legal claim, and they name the date."""

from __future__ import annotations

import json
import re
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
    assert "follow the rules date" in en
    assert "prices do not change" not in en
    assert "legally required" not in en
    nl = _section(
        DOCS / "nl" / "economics.md",
        "## Ondergrens voor de terugleverprijs en terugleverkosten",
        "## Verder lezen",
    )
    assert "50%" in nl
    assert "volgen de regeldatum" in nl
    assert "veranderen de prijzen niet" not in nl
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


def test_frank_migration_doc_present_and_linked() -> None:
    for lang in ("en", "nl"):
        text = (DOCS / lang / "migration-frank-quarter-prices.md").read_text(
            encoding="utf-8"
        )
        for needle in (
            "sensor.alpha_ems_import_price",
            "sensor.alpha_ems_export_price",
            "fqp_no_longer_needed",
            "frank_entry_id",
        ):
            assert needle in text, (lang, needle)
        entities = (DOCS / lang / "entities.md").read_text(encoding="utf-8")
        assert "migration-frank-quarter-prices.md" in entities


def test_rule_values_listed_with_status_and_source_in_both_languages() -> None:
    from custom_components.alpha_ems_manager.ems.tariffs import rules

    for lang, heading, end, confirmed in (
        ("en", "## Supplier registry, 2027 rules", "## Further reading", "confirmed"),
        (
            "nl",
            "## Leveranciersregister, regels voor 2027",
            "## Verder lezen",
            "bevestigd",
        ),
    ):
        text = _section(DOCS / lang / "economics.md", heading, end)
        assert confirmed in text
        for row in rules.describe():
            if row["source_url"]:
                assert row["source_url"] in text


def test_updating_tariffs_docs_in_both_languages() -> None:
    for lang, heading, end in (
        ("en", "## Updating tariffs", "## Further reading"),
        ("nl", "## Tarieven bijwerken", "## Verder lezen"),
    ):
        text = _section(DOCS / lang / "economics.md", heading, end)
        for needle in (
            "registry_override.json",
            "<config>/alpha_ems_manager/",
            "tariff_registry_invalid",
            "tariff_registry",
            "any_uncertain",
            "registry_remote_update",
            "tax_reduction_eur_year",
            "valid_from",
        ):
            assert needle in text, (lang, needle)


_OPTION_STEPS = (
    "supplier",
    "supplier_terms",
    "supplier_terms_next",
    "supplier_advanced",
    "economics",
    "advanced",
)
_DOC_HEADINGS = {
    "en": "## Supplier and prices, economics and advanced",
    "nl": "## Leverancier en prijzen, economie en geavanceerd",
}


def _step_section(lang: str) -> str:
    text = (DOCS / lang / "configuration.md").read_text(encoding="utf-8")
    start = text.index(_DOC_HEADINGS[lang])
    return text[start : text.index("\n## ", start + 4)]


def _documented_rows(lang: str) -> dict[str, set[str]]:
    rows: dict[str, set[str]] = {}
    for line in _step_section(lang).splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 3 and cells[0].startswith("`") and cells[0] != "`":
            rows[cells[0].strip("`")] = set(re.findall(r"`([a-z0-9_]+)`", cells[2]))
    return rows


def test_configuration_docs_name_the_same_option_steps_and_fields() -> None:
    en, nl = _documented_rows("en"), _documented_rows("nl")
    assert set(en) == set(_OPTION_STEPS)
    assert en == nl


def test_configuration_docs_match_the_translations() -> None:
    root = DOCS.parent / "custom_components" / "alpha_ems_manager" / "translations"
    for lang in ("en", "nl"):
        steps = json.loads((root / f"{lang}.json").read_text(encoding="utf-8"))[
            "options"
        ]["step"]
        documented = _documented_rows(lang)
        for step in _OPTION_STEPS:
            title = steps[step]["title"]
            assert title in _step_section(lang), (lang, step, title)
            fields = set(steps[step]["data"])
            for field in documented[step]:
                if field.endswith("_") or field in ("confirm", "override"):
                    continue
                assert field in fields, (lang, step, field)
            if step not in ("supplier_terms", "supplier_terms_next", "advanced"):
                assert fields <= documented[step], (lang, step, fields)


def test_warranty_source_stated_in_both_languages() -> None:
    en = (DOCS / "en" / "economics.md").read_text(encoding="utf-8")
    nl = (DOCS / "nl" / "economics.md").read_text(encoding="utf-8")
    assert "3,110 cycles" in en and "10 years" in en and "alphaess.com" in en
    assert "3.110 cycli" in nl and "10 jaar" in nl and "alphaess.com" in nl
    assert "battery_warranty_cycles" in en and "battery_warranty_cycles" in nl


def test_economics_docs_describe_the_frank_2027_feed_in_rule():
    for lang, heading, end, number, zero, exception in (
        (
            "en",
            "## Export price floor and feed-in fee",
            "## Further reading",
            "0.01815",
            "zero or negative market price",
            "except for Frank Energie dynamic from 2027",
        ),
        (
            "nl",
            "## Ondergrens voor de terugleverprijs en terugleverkosten",
            "## Verder lezen",
            "0,01815",
            "nul of negatieve marktprijs",
            "behalve voor Frank Energie dynamisch vanaf 2027",
        ),
    ):
        section = _section(DOCS / lang / "economics.md", heading, end)
        assert number in section
        assert "50%" in section
        assert zero in section
        # The general "not assumed" sentence is qualified, not contradicted.
        assert exception in section


def test_2027_primary_sources_listed_in_both_languages() -> None:
    for lang, heading, end in (
        ("en", "## Supplier registry, 2027 rules", "## Further reading"),
        ("nl", "## Leveranciersregister, regels voor 2027", "## Verder lezen"),
    ):
        text = _section(DOCS / lang / "economics.md", heading, end)
        assert "https://zoek.officielebekendmakingen.nl/stcrt-2026-41510.html" in text
        assert (
            "https://www.frankenergie.nl/nl/dynamisch-energiecontract/"
            "dynamisch-energiecontract-vergelijken"
        ) in text
        assert "28-12-2026" in text
