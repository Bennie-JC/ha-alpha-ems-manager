"""The generic dashboard in docs/dashboards must only use real entity ids."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from custom_components.alpha_ems_manager.const import PLATFORMS
from tests.entity_ids import (
    ALL_ENTITY_IDS,
    DEFERRABLE_DEVICE_ENTITY_IDS,
    EMERGENCY_RESERVE_ENTITY_IDS,
    EV_PLAN_ENTITY_IDS,
    EXPECTATION_OPTIONAL_ENTITIES,
    EXPORT_SAMPLE_DEVICE_ENTITY_IDS,
    OUTAGE_ENTITY_IDS,
    PAYBACK_DEVICE_ENTITY_IDS,
)

DASHBOARD = (
    Path(__file__).resolve().parents[1] / "docs" / "dashboards" / "alpha-ems.yaml"
)
# Domains follow the integration's PLATFORMS; longest first so binary_sensor
# is tried before sensor.
ENTITY_ID_DOMAINS = sorted(PLATFORMS, key=len, reverse=True)
ENTITY_ID = re.compile(r"\b(?:" + "|".join(ENTITY_ID_DOMAINS) + r")\.[a-z0-9_]+")
CORE_CARDS = {
    "entities",
    "statistic",
    "history-graph",
    "horizontal-stack",
    "vertical-stack",
    "gauge",
    "glance",
    "markdown",
    "conditional",
}


def _load(text: str | None = None) -> dict:
    return yaml.safe_load(
        DASHBOARD.read_text(encoding="utf-8") if text is None else text
    )


def _unknown_ids(text: str) -> set[str]:
    """Return entity ids in ``text`` (any place, also templates) not in the list."""
    known = (
        set(ALL_ENTITY_IDS)
        | set(DEFERRABLE_DEVICE_ENTITY_IDS)
        | set(EV_PLAN_ENTITY_IDS)
        | set(OUTAGE_ENTITY_IDS)
        | set(EMERGENCY_RESERVE_ENTITY_IDS)
        | set(PAYBACK_DEVICE_ENTITY_IDS)
        | set(EXPORT_SAMPLE_DEVICE_ENTITY_IDS)
        | set(EXPECTATION_OPTIONAL_ENTITIES)
    )
    return set(ENTITY_ID.findall(text)) - known


def _cards(node):
    """Yield ``node`` and the cards nested in stacks (``cards``) or sections."""
    yield node
    for child in node.get("cards", []):
        yield from _cards(child)


def _view_cards(view: dict):
    for section in view.get("sections", []):
        for top in section["cards"]:
            yield from _cards(top)


def test_dashboard_has_unique_section_views():
    views = _load()["views"]
    assert len(views) == 12
    assert len({view["path"] for view in views}) == len(views)
    assert {view["type"] for view in views} == {"sections"}


def test_every_entity_id_exists():
    text = DASHBOARD.read_text(encoding="utf-8")
    assert len(set(ENTITY_ID.findall(text))) >= 20
    assert _unknown_ids(text) == set()


def test_made_up_entity_id_is_caught():
    text = DASHBOARD.read_text(encoding="utf-8")
    broken = text.replace(
        "sensor.alpha_ems_net_return_today", "sensor.alpha_ems_net_benefit", 1
    )
    assert _unknown_ids(broken) == {"sensor.alpha_ems_net_benefit"}
    # In a target block and in a template as well.
    extra = text + "\n# target:\n#   entity_id: sensor.alpha_ems_made_up\n"
    assert _unknown_ids(extra) == {"sensor.alpha_ems_made_up"}
    templated = text + "\n# {{ states('sensor.alpha_ems_plan_deviation') }}\n"
    assert _unknown_ids(templated) == {"sensor.alpha_ems_plan_deviation"}


def test_all_views_use_core_cards_only():
    for view in _load()["views"]:
        types = {card["type"] for card in _view_cards(view)}
        assert types <= CORE_CARDS, (view["title"], types)


def test_every_statistic_card_has_a_period():
    cards = [c for v in _load()["views"] for c in _view_cards(v)]
    stats = [card for card in cards if card["type"] == "statistic"]
    # The dashboard emits no statistic cards since #5620; if one is added
    # again it must carry a period.
    assert all("period" in card for card in stats)
