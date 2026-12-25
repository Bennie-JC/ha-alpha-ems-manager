"""Reserve page, advanced menu and value-origin texts exist in en and nl."""

from __future__ import annotations

import json
import re
from pathlib import Path

TRANSLATIONS = (
    Path(__file__).parents[1]
    / "custom_components"
    / "alpha_ems_manager"
    / "translations"
)
LANGUAGES = ("en", "nl")
_PLACEHOLDER = re.compile(r"\{[a-z_0-9]+\}")
_ENTITY_ID = re.compile(r"\b[a-z_]+\.[a-z0-9_]+\b")


def _load(lang: str) -> dict:
    return json.loads((TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"))


def _get(data: dict, path: str):
    node = data
    for part in path.split("."):
        node = node[part]
    return node


def _leaves(node, prefix: str):
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _leaves(value, f"{prefix}.{key}")
    else:
        yield prefix


def _found(roots: tuple[str, ...]) -> set[str]:
    en = _load("en")
    return {leaf for root in roots for leaf in _leaves(_get(en, root), root)}


def _placeholders(text: str) -> set[str]:
    return set(_PLACEHOLDER.findall(text))


def test_pinned_keys_exist_with_identical_placeholders() -> None:
    en, nl = _load("en"), _load("nl")
    for key in EXPECTED_KEYS:
        en_text, nl_text = _get(en, key), _get(nl, key)
        assert isinstance(en_text, str) and en_text.strip(), key
        assert isinstance(nl_text, str) and nl_text.strip(), key
        assert _placeholders(en_text) == _placeholders(nl_text), key


def test_pinned_keys_equal_the_keys_of_the_component() -> None:
    assert set(EXPECTED_KEYS) == _found(ROOTS)
    assert len(set(EXPECTED_KEYS)) == len(EXPECTED_KEYS)
    nl_roots = {
        leaf for root in ROOTS for leaf in _leaves(_get(_load("nl"), root), root)
    }
    assert nl_roots == set(EXPECTED_KEYS)


def test_no_text_contains_an_entity_id() -> None:
    for lang in LANGUAGES:
        data = _load(lang)
        for key in EXPECTED_KEYS:
            text = _PLACEHOLDER.sub("", _get(data, key))
            assert not _ENTITY_ID.search(text), (lang, key)


ROOTS = (
    "options.step.emergency",
    "options.step.advanced_menu",
    "options.step.control_targets",
    "selector.value_origin",
    "options.error.auto_control_gate_closed",
)

EXPECTED_KEYS = (
    "options.step.emergency.title",
    "options.step.emergency.description",
    "options.step.emergency.data.emergency_reserve_enabled",
    "options.step.emergency.data.emergency_reserve_override_percent",
    "options.step.emergency.data.emergency_reserve_allow_load_below_target",
    "options.step.emergency.data.emergency_critical_load_kw",
    "options.step.emergency.data.emergency_latitude",
    "options.step.emergency.data.emergency_longitude",
    "options.step.emergency.data.emergency_postcode",
    "options.step.emergency.data.emergency_dso",
    "options.step.emergency.data.emergency_knmi_api_key",
    "options.step.emergency.data.emergency_calendar_entity",
    "options.step.emergency.data.emergency_target_normal",
    "options.step.emergency.data.emergency_target_winter",
    "options.step.emergency.data.emergency_target_elevated",
    "options.step.emergency.data.emergency_target_storm",
    "options.step.emergency.data.emergency_target_announced",
    "options.step.emergency.data.emergency_winter_start_month",
    "options.step.emergency.data.emergency_winter_end_month",
    "options.step.emergency.data.outage_areas",
    "options.step.emergency.data.outage_devices",
    "options.step.emergency.data.outage_entities",
    "options.step.emergency.data.outage_automatic_control",
    "options.step.emergency.data.outage_private_simulation_approved",
    "options.step.emergency.data.outage_work_mode_bad_values",
    "options.step.emergency.data.outage_numeric_ups_code_enabled",
    "options.step.emergency.data_description.emergency_reserve_enabled",
    "options.step.emergency.data_description.emergency_reserve_override_percent",
    "options.step.emergency.data_description.emergency_reserve_allow_load_below_target",
    "options.step.emergency.data_description.emergency_critical_load_kw",
    "options.step.emergency.data_description.emergency_latitude",
    "options.step.emergency.data_description.emergency_longitude",
    "options.step.emergency.data_description.emergency_postcode",
    "options.step.emergency.data_description.emergency_dso",
    "options.step.emergency.data_description.emergency_knmi_api_key",
    "options.step.emergency.data_description.emergency_calendar_entity",
    "options.step.emergency.data_description.emergency_target_normal",
    "options.step.emergency.data_description.emergency_target_winter",
    "options.step.emergency.data_description.emergency_target_elevated",
    "options.step.emergency.data_description.emergency_target_storm",
    "options.step.emergency.data_description.emergency_target_announced",
    "options.step.emergency.data_description.emergency_winter_start_month",
    "options.step.emergency.data_description.emergency_winter_end_month",
    "options.step.emergency.data_description.outage_areas",
    "options.step.emergency.data_description.outage_devices",
    "options.step.emergency.data_description.outage_entities",
    "options.step.emergency.data_description.outage_automatic_control",
    "options.step.emergency.data_description.outage_private_simulation_approved",
    "options.step.emergency.data_description.outage_work_mode_bad_values",
    "options.step.emergency.data_description.outage_numeric_ups_code_enabled",
    "options.step.advanced_menu.title",
    "options.step.advanced_menu.description",
    "options.step.advanced_menu.menu_options.control",
    "options.step.advanced_menu.menu_options.energy",
    "options.step.advanced_menu.menu_options.advanced",
    "options.step.advanced_menu.menu_options.supplier_advanced",
    "options.step.advanced_menu.menu_options.control_targets",
    "options.step.advanced_menu.menu_options.dashboard_rebuild",
    # #3957: the rooms entry of the advanced menu.
    "options.step.advanced_menu.menu_options.rooms",
    "options.step.control_targets.title",
    "options.step.control_targets.description",
    "options.step.control_targets.data.airco_device",
    "options.step.control_targets.data.boiler_device",
    "options.step.control_targets.data.ev_charger_device",
    "options.step.control_targets.data.ev_charger_entity",
    "options.step.control_targets.data.ev_charge_switch_entity",
    "options.step.control_targets.data.ev_current_number_entity",
    "options.step.control_targets.data.ev_power_number_entity",
    "options.step.control_targets.data.ev_mode_select_entity",
    # #3896: read-back source for the charger current limit.
    "options.step.control_targets.data.ev_limit_readback_entity",
    "options.step.control_targets.data_description.airco_device",
    "options.step.control_targets.data_description.boiler_device",
    "options.step.control_targets.data_description.ev_charger_device",
    "options.step.control_targets.data_description.ev_charger_entity",
    "options.step.control_targets.data_description.ev_charge_switch_entity",
    "options.step.control_targets.data_description.ev_current_number_entity",
    "options.step.control_targets.data_description.ev_power_number_entity",
    "options.step.control_targets.data_description.ev_mode_select_entity",
    "options.step.control_targets.data_description.ev_limit_readback_entity",
    "selector.value_origin.options.auto",
    "selector.value_origin.options.learned",
    "selector.value_origin.options.unconfirmed",
    "selector.value_origin.options.user",
    "options.error.auto_control_gate_closed",
    "options.step.emergency.data.emergency_clear_fields",
    "options.step.emergency.data_description.emergency_clear_fields",
)
