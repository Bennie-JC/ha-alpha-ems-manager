"""Table tests for the shared multilingual discovery vocabulary."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.discovery import vocab
from custom_components.alpha_ems_manager.ems.discovery.vocab import (
    fold,
    has_prefix,
    has_word,
    tokenize,
)

CLASSIFY = Path(vocab.__file__).parent / "classify"


@pytest.mark.parametrize(
    ("role", "name"),
    [
        ("GRID", "Netz Zähler"),
        ("GRID", "Stromnetz"),
        ("GRID", "Réseau"),
        ("GRID", "Grid power"),
        ("IMPORT", "Afname totaal"),
        ("IMPORT", "Netzbezug"),
        ("IMPORT", "Soutirage"),
        ("IMPORT", "Energy imported"),
        ("EXPORT", "Teruglevering"),
        ("EXPORT", "Einspeisung"),
        ("EXPORT", "Revente"),
        ("EXPORT", "Energy exported"),
        ("PV", "Zonnepanelen"),
        ("PV", "Photovoltaik"),
        ("PV", "Production photovoltaïque"),
        ("PV", "Solar power"),
        ("LOAD", "Huisverbruik verbruik"),
        ("LOAD", "Hausverbrauch"),
        ("LOAD", "Consommation maison"),
        ("LOAD", "House load"),
        ("BATTERY", "Batterij"),
        ("BATTERY", "Akku"),
        ("BATTERY", "Batterie"),
        ("BATTERY", "Battery"),
        ("CHARGER", "Laadpaal"),
        ("CHARGER", "Ladestation"),
        ("CHARGER", "Ladesäule"),
        ("CHARGER", "Borne de recharge"),
        ("CHARGER", "Wallbox"),
        ("VEHICLE", "Voertuig"),
        ("VEHICLE", "Fahrzeug"),
        ("VEHICLE", "Voiture"),
        ("VEHICLE", "Vehicle"),
        ("TARIFF", "Stroomprijs"),
        ("TARIFF", "Strompreis"),
        ("TARIFF", "Prix"),
        ("TARIFF", "Tariff"),
        ("INVERTER", "Omvormer"),
        ("INVERTER", "Wechselrichter"),
        ("INVERTER", "Onduleur"),
        ("INVERTER", "Inverter"),
    ],
)
def test_role_matches_localized_names(role: str, name: str) -> None:
    assert has_word(tokenize(name), getattr(vocab, role))


@pytest.mark.parametrize(
    ("role", "name"),
    [
        ("CHARGER", "carbon"),
        ("VEHICLE", "carpet"),
        ("PV", "pvc pipe"),
        ("GRID", "gridlock"),
        ("BATTERY", "Last"),
        ("LOAD", "Aus"),
    ],
)
def test_no_substring_or_ambiguous_matches(role: str, name: str) -> None:
    assert not has_word(tokenize(name), getattr(vocab, role))


def test_fold_strips_accents_and_case() -> None:
    assert fold("ÉNERGIE") == "energie"
    assert fold("Straße") == "strasse"
    assert tokenize("Ladesäule 1", None) == {"ladesaule", "1"}


def test_prefix_matching_is_limited_to_documented_prefixes() -> None:
    assert has_prefix(tokenize("Laadpaaltje"), vocab.PREFIXES["charger"])
    assert has_prefix(tokenize("Zonnepanelen oost"), vocab.PREFIXES["pv"])
    assert not has_prefix(tokenize("Laden"), vocab.PREFIXES["charger"])


def test_all_tokens_are_folded_ascii() -> None:
    for name, value in vars(vocab).items():
        if isinstance(value, frozenset) and name.isupper():
            for token in value:
                assert token == fold(token), (name, token)
                assert token.isascii(), (name, token)


@pytest.mark.parametrize(
    "module", ["grid_pv", "battery_inverter", "ev_charger", "misc"]
)
def test_classifiers_hold_no_inline_token_frozensets(module: str) -> None:
    source = (CLASSIFY / f"{module}.py").read_text(encoding="utf-8")
    assert not re.search(r"frozenset\(\s*\{\s*[\"']", source)
    assert "vocab import" in source


@pytest.mark.parametrize("word", ["levering", "energielevering"])
def test_bare_dutch_delivery_is_not_export(word: str) -> None:
    # "levering" is supply from the grid (import); only "teruglevering" exports.
    assert not has_word(tokenize(word), vocab.EXPORT)
