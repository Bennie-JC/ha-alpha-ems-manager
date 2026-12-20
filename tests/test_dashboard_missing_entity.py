"""The generated dashboard never references an entity that is not created.

A card that points at an absent entity renders "Entiteit niet gevonden" (nl) or
"Entity not found" (en) in the browser; the e2e run fails on those texts
(``scripts.dashboard_e2e.browser.BAD_TEXT``). This is the profile-level twin:
render the dashboard for profiles with and without boiler planning and check
every referenced entity against the ids the integration creates.
"""

from __future__ import annotations

import json
import re

import pytest

from custom_components.alpha_ems_manager import sensor
from custom_components.alpha_ems_manager.dashboard import (
    InstallationProfile,
    build_dashboard,
)
from scripts.dashboard_e2e.browser import BAD_TEXT
from scripts.dashboard_registry_check import collect_entities
from scripts.export_dashboard import default_entity_ids

# Created on every install; the boiler sensors are registered conditionally.
_ID_IN_TEXT = re.compile(r"\b(?:binary_)?sensor\.[a-z0-9_]+")
ALWAYS = default_entity_ids()
ALL_IDS = {
    **ALWAYS,
    sensor.BOILER_LEGIONELLA_NEXT_SENSOR.key: "sensor.alpha_ems_boiler_legionella_next",
    sensor.EXPECTATION_BOILER_SENSOR.key: "sensor.alpha_ems_expected_boiler",
}
PLAN_KEY = sensor.EXPECTATION_BOILER_SENSOR.key


def _created(plan: bool) -> set[str]:
    """Ids the integration creates: the plan sensor only with planning on."""
    return {v for k, v in ALL_IDS.items() if plan or k != PLAN_KEY}


def _missing(profile: InstallationProfile, language: str, resolver=None) -> set[str]:
    # The resolver always answers, so a card that ignores the profile flag
    # references an id that is not created.
    config = build_dashboard(profile, resolver or ALL_IDS.get, language=language)
    created = _created(profile.has_boiler_plan)
    # Markdown cards embed ids in templates, which collect_entities cannot see.
    referenced = collect_entities(config) | set(_ID_IN_TEXT.findall(json.dumps(config)))
    return {e for e in referenced if e not in created}


def _profile(plan: bool) -> InstallationProfile:
    return InstallationProfile(
        has_pv=True,
        has_boiler=True,
        has_boiler_plan=plan,
        boiler_temperature_entity="sensor.tank_temperature",
    )


@pytest.mark.parametrize("language", ["nl", "en"])
@pytest.mark.parametrize("plan", [True, False], ids=["plan-on", "plan-off"])
def test_generated_dashboard_references_only_created_entities(plan, language):
    # The tank temperature is the user's own sensor, not an integration entity.
    assert _missing(_profile(plan), language) <= {"sensor.tank_temperature"}


def test_plan_on_really_renders_the_planned_card():
    on = str(build_dashboard(_profile(True), ALL_IDS.get, language="nl"))
    off = str(build_dashboard(_profile(False), ALL_IDS.get, language="nl"))
    assert ALL_IDS[PLAN_KEY] in on
    assert ALL_IDS[PLAN_KEY] not in off


def test_a_missing_entity_is_found_negative_fixture():
    # Resolve the expected-boiler key to an entity nobody creates.
    def broken(key: str) -> str | None:
        if key == "expected_boiler":
            return "sensor.alpha_ems_not_created"
        return ALL_IDS.get(key)

    assert "sensor.alpha_ems_not_created" in _missing(_profile(True), "nl", broken)


@pytest.mark.parametrize("text", ["Entiteit niet gevonden", "Entity not found"])
def test_both_languages_are_failing_texts(text):
    assert BAD_TEXT.search(text)
