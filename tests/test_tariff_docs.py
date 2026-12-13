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
    assert "follow the switch date" in en
    assert "prices do not change" not in en
    assert "legally required" not in en
    nl = _section(
        DOCS / "nl" / "economics.md",
        "## Ondergrens voor de terugleverprijs en terugleverkosten",
        "## Verder lezen",
    )
    assert "50%" in nl
    assert "volgen de wisseldatum" in nl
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
            "own_price_source_enabled",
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
