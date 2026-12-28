"""Dashboard titles follow the language, NL or EN, with an EN fallback (#1147)."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from custom_components.alpha_ems_manager.dashboard import (
    InstallationProfile,
    build_dashboard,
)
from custom_components.alpha_ems_manager.dashboard.profile_stub import DeviceView
from custom_components.alpha_ems_manager.dashboard.titles import TITLES

FULL = InstallationProfile(
    has_pv=True,
    has_battery=True,
    has_ev=True,
    has_heating_cooling=True,
    has_boiler=True,
    has_boiler_plan=True,
    has_outage_management=True,
    devices=(
        DeviceView("Washer", "Kitchen", "washing_machine", "certain", ("sensor.w",)),
        DeviceView("Dryer", None, "dryer", "certain", ("sensor.d",)),
        DeviceView("Dish", None, "dishwasher", "certain", ("sensor.dw",)),
        DeviceView("Tank", None, "boiler", "certain", ("sensor.b",)),
        DeviceView("Car", None, "ev_charger", "certain", ("sensor.c",)),
        DeviceView("Split", None, "air_conditioner", "certain", ("sensor.a",)),
        DeviceView("Pump", None, "heat_pump", "certain", ("sensor.h",)),
        DeviceView("Thing", None, "other", "uncertain", ("sensor.t",)),
    ),
)


def _resolve(key: str) -> str:
    return f"sensor.synthetic_{key}"


def _titles(node: Any) -> list[str]:
    """All title and name strings in a config (the dashboard and view titles too)."""
    found: list[str] = []
    if isinstance(node, dict):
        for field, value in node.items():
            if field in ("title", "name") and isinstance(value, str):
                found.append(value)
            else:
                found += _titles(value)
    elif isinstance(node, list):
        for item in node:
            found += _titles(item)
    return found


def _used_keys(profile: InstallationProfile) -> set[str]:
    used: set[str] = set()

    def record(key: str) -> str:
        used.add(key)
        return TITLES["en"][key]

    build_dashboard(profile, _resolve, titles=record)
    return used


def test_key_sets_are_equal():
    assert set(TITLES["nl"]) == set(TITLES["en"])


def test_no_empty_value():
    for language, table in TITLES.items():
        for key, value in table.items():
            assert value.strip(), (language, key)


def test_every_used_key_is_in_the_table():
    used = _used_keys(FULL)
    assert used
    for language, table in TITLES.items():
        assert used <= set(table), (language, used - set(table))


def test_every_table_key_is_used():
    assert _used_keys(FULL) == set(TITLES["en"])


def test_unknown_key_in_generator_fails_the_check():
    def record(key: str) -> str:
        return TITLES["en"]["no_such_key"]

    with pytest.raises(KeyError):
        build_dashboard(FULL, _resolve, titles=record)


@pytest.mark.parametrize("language", ["nl", "en"])
def test_language_gives_only_that_languages_titles(language):
    other = "en" if language == "nl" else "nl"
    # Device names and areas are the user's own text, not titles.
    profile = dataclasses.replace(FULL, devices=())
    titles = _titles(build_dashboard(profile, _resolve, language=language))
    own = set(TITLES[language].values())
    assert titles
    assert set(titles) <= own
    # Strings that differ between the languages never leak from the other one.
    foreign = set(TITLES[other].values()) - own
    assert not set(titles) & foreign


@pytest.mark.parametrize("language", ["fr", "de", "", None, "xx-YY"])
def test_unknown_language_falls_back_to_english(language):
    assert build_dashboard(FULL, _resolve, language=language) == build_dashboard(
        FULL, _resolve, language="en"
    )


def test_regional_variant_uses_base_language():
    assert build_dashboard(FULL, _resolve, language="nl-BE") == build_dashboard(
        FULL, _resolve, language="nl"
    )


def test_default_language_is_english():
    assert build_dashboard(FULL, _resolve) == build_dashboard(
        FULL, _resolve, language="en"
    )


@pytest.mark.parametrize("language", ["nl", "en"])
def test_no_bare_export_label_in_the_generated_dashboard(language):
    """Every export label names battery or net (#4498), in both languages."""
    import json

    text = json.dumps(
        build_dashboard(FULL, _resolve, language=language), ensure_ascii=False
    )
    titles = TITLES[language]
    for key in ("plan_action_export", "energy_row_export"):
        assert key in titles
    assert titles["plan_action_export"] in text
    assert titles["energy_row_export"] in text
    battery, net = ("batterij", "Netto") if language == "nl" else ("battery", "Net")
    assert battery in titles["plan_action_export"]
    assert net in titles["energy_row_export"]
    # The old bare labels are gone from the generated output.
    for bare in ("Export (kWh)", "Export, ", "Terugleveren, "):
        assert bare not in text
