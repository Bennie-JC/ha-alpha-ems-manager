"""The entity docs carry the real entity count, the same in both languages."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.entity_ids import ALL_ENTITY_IDS

ROOT = Path(__file__).resolve().parents[1]
PAGES = {
    "en": ROOT / "docs" / "en" / "entities.md",
    "nl": ROOT / "docs" / "nl" / "entities.md",
}
MARKER = re.compile(r"<!--\s*entity-count:\s*(\d+)\s*-->")
MIGRATION_SENSORS = (
    "sensor.alpha_ems_learning_days",
    "sensor.alpha_ems_forecast_error_yesterday",
)


def _marker(lang: str) -> int:
    found = MARKER.findall(PAGES[lang].read_text(encoding="utf-8"))
    assert len(found) == 1, f"{lang}: expected exactly one entity-count marker"
    return int(found[0])


@pytest.mark.parametrize("lang", sorted(PAGES))
def test_marker_matches_the_entity_list(lang: str) -> None:
    assert _marker(lang) == len(ALL_ENTITY_IDS)


def test_languages_carry_the_same_count() -> None:
    assert _marker("en") == _marker("nl")


@pytest.mark.parametrize("lang", sorted(PAGES))
def test_visible_sentence_shows_the_count(lang: str) -> None:
    text = PAGES[lang].read_text(encoding="utf-8")
    before = text[: MARKER.search(text).start()]
    sentence = [line for line in before.splitlines() if line.strip()][-1]
    assert (
        f"{len(ALL_ENTITY_IDS)} " in sentence or f"{len(ALL_ENTITY_IDS)}." in sentence
    )


@pytest.mark.parametrize("lang", sorted(PAGES))
def test_every_entity_is_documented(lang: str) -> None:
    text = PAGES[lang].read_text(encoding="utf-8")
    missing = [e for e in ALL_ENTITY_IDS if f"`{e}`" not in text]
    # Entities the overview names by section only are still named in a section.
    assert missing == []


@pytest.mark.parametrize("lang", sorted(PAGES))
def test_migration_table_covers_deprecated_sensors(lang: str) -> None:
    text = PAGES[lang].read_text(encoding="utf-8")
    for entity in MIGRATION_SENSORS:
        assert re.search(rf"^\| `{entity}`", text, re.MULTILINE), entity


def test_languages_agree_in_structure() -> None:
    def headings(lang: str) -> list[int]:
        text = PAGES[lang].read_text(encoding="utf-8")
        return [len(m) for m in re.findall(r"^(#+) ", text, re.MULTILINE)]

    assert headings("en") == headings("nl")


@pytest.mark.parametrize("lang", sorted(PAGES))
def test_ev_unknown_reasons_and_thresholds_are_documented(lang: str) -> None:
    from custom_components.alpha_ems_manager.ems.ev import expectation

    text = PAGES[lang].read_text(encoding="utf-8")
    for code in (
        "not_connected",
        "not_planned",
        "ev_shadow_only",
        "pattern_unreliable",
    ):
        assert f"`{code}`" in text, f"{lang}: {code} missing"
    spread = f"{expectation.MAX_SPREAD:g}"
    if lang == "nl":
        spread = spread.replace(".", ",")
    assert f"{expectation.MIN_CHARGING_DAYS} laaddagen" in text or (
        f"{expectation.MIN_CHARGING_DAYS} charging days" in text
    )
    assert f"{expectation.PATTERN_WINDOW_DAYS} " in text
    assert spread in text
