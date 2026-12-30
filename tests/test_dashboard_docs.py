"""The Lovelace examples in docs/*/dashboard.md must stay valid and honest."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
from homeassistant.util import slugify

from custom_components.alpha_ems_manager.sensor import EV_PLAN_SENSORS, SENSORS

DOCS = Path(__file__).resolve().parents[1] / "docs"
PAGES = [DOCS / "en" / "dashboard.md", DOCS / "nl" / "dashboard.md"]
STANDARD_CARDS = {"entities", "statistic", "history-graph", "horizontal-stack"}
BLOCK = re.compile(r"^```yaml([^\n]*)\n(.*?)^```", re.S | re.M)
PLACEHOLDER = re.compile(r"sensor\.<device>_([a-z0-9_]+)")


def _blocks(page: Path) -> list[tuple[bool, str]]:
    found = BLOCK.findall(page.read_text(encoding="utf-8"))
    return [("optional" in info, body) for info, body in found]


def _cards(node):
    """Yield the card itself and the cards nested through ``cards:`` stacks.

    Other ``type`` keys (such as the ApexCharts series type) are not cards.
    """
    yield node
    for child in node.get("cards", []):
        yield from _cards(child)


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.parent.name)
def test_every_yaml_block_parses(page):
    blocks = _blocks(page)
    assert len(blocks) >= 4
    assert any(optional for optional, _ in blocks)
    for _, body in blocks:
        assert isinstance(yaml.safe_load(body), dict)


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.parent.name)
def test_placeholders_map_to_real_sensors(page):
    slugs = {slugify(description.name) for description in (*SENSORS, *EV_PLAN_SENSORS)}
    used = set()
    for _, body in _blocks(page):
        used.update(PLACEHOLDER.findall(body))
    assert len(used) >= 8
    assert used <= slugs, sorted(used - slugs)
    # No concrete entity id may be written in a block.
    for _, body in _blocks(page):
        assert not re.search(r"sensor\.(?!<device>)", body)


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.parent.name)
def test_non_optional_cards_are_standard(page):
    for optional, body in _blocks(page):
        types = {card["type"] for card in _cards(yaml.safe_load(body))}
        if optional:
            assert types == {"custom:apexcharts-card"}
        else:
            assert types <= STANDARD_CARDS, types


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.parent.name)
def test_page_explains_how_to_find_the_entity_id(page):
    text = page.read_text(encoding="utf-8")
    assert "<device>" in text
    assert re.search(r"Devices & services|Apparaten en diensten", text)


SERIES_NAMES = {
    "en": "Own consumption from battery",
    "nl": "Eigen verbruik uit batterij",
}


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.parent.name)
def test_battery_outlook_chart_counts_self_consume_discharge(page):
    charts = [
        yaml.safe_load(body)
        for optional, body in _blocks(page)
        if optional and "sensor.<device>_lp_plan_series" in body
    ]
    assert len(charts) == 1
    chart = charts[0]
    assert chart["type"] == "custom:apexcharts-card"
    (series,) = chart["series"]
    assert series["entity"] == "sensor.<device>_lp_plan_series"
    assert series["name"] == SERIES_NAMES[page.parent.name]
    generator = series["data_generator"]
    assert "self_consume" in generator
    assert "battery_kw < 0" in generator
    assert "-q.battery_kw" in generator
    assert "* 0.25" in chart["apex_config"]["tooltip"]["y"]["formatter"]


NOT_INTEGRATION = (
    "sensor.alpha_ems_battery_savings_today",
    "sensor.alpha_ems_trade_result",
    "input_number.alpha_ems_trade_result",
    "automation.alpha_ems_daily_battery_accounting",
)


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.parent.name)
def test_page_names_entities_that_are_not_part_of_the_integration(page):
    text = page.read_text(encoding="utf-8")
    for name in (*NOT_INTEGRATION, "last_campaign_trade_result_eur", "net return"):
        if name == "net return" and page.parent.name == "nl":
            name = "nettoresultaat van vandaag"
        assert name in text, name


def test_dashboard_yaml_references_none_of_the_foreign_entities():
    text = (DOCS / "dashboards" / "alpha-ems.yaml").read_text(encoding="utf-8")
    for name in NOT_INTEGRATION:
        assert name not in text, name


def test_dashboard_yaml_prints_the_ev_expectation_reason():
    # Parse the yaml: the generator dumps the card content as a quoted scalar in
    # which single quotes are doubled, so the raw file text is no stable pin.
    config = yaml.safe_load((DOCS / "dashboards" / "alpha-ems.yaml").read_text("utf-8"))
    text = "\n".join(
        card["content"]
        for view in config["views"]
        for section in view.get("sections", [])
        for card in section.get("cards", [])
        if card.get("type") == "markdown"
    )
    for day in ("today", "tomorrow"):
        entity = f"sensor.alpha_ems_expected_ev_charging_{day}"
        assert f"state_attr('{entity}', 'unavailable_reason_text')" in text


@pytest.mark.parametrize("page", PAGES, ids=["en", "nl"])
def test_finance_card_and_comparison_view_are_documented(page: Path):
    text = page.read_text(encoding="utf-8")
    assert "seven periods" in text or "zeven perioden" in text
    assert "provisional" in text or "voorlopig" in text
    assert "not final" in text or "nog niet definitief" in text
    assert "Month and year comparison" in text or "Vergelijking maand en jaar" in text
