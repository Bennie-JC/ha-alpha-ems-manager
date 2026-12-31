"""Guard for the finance texts: investment fields and realised savings sensors.

``EXPECTED_KEYS`` pins every dotted key of the finance component. The guard
also derives the keys from the merged code (the ``economics`` options step and
the realised savings sensors and their reason), so a key that the code
references but the tuple lacks fails here, not only a pinned key that is
missing from a language file.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from custom_components.alpha_ems_manager.const import (
    CONF_BOILER_INVESTMENT_EUR,
    CONF_HEAT_PUMP_INVESTMENT_EUR,
    CONF_PV_INVESTMENT_EUR,
    SENSOR_NET_RETURN_AFTER_WEAR,
    SENSOR_PAYBACK_BATTERY,
    SENSOR_PAYBACK_BOILER,
    SENSOR_PAYBACK_HEAT_PUMP,
    SENSOR_PAYBACK_PV,
    SENSOR_PAYBACK_TOTAL,
    SENSOR_SAVINGS_VS_NO_BATTERY,
    SENSOR_SAVINGS_VS_SELF_CONSUMPTION,
)
from custom_components.alpha_ems_manager.data_provider.reasons import (
    REASON_LEGACY_BASELINE_PENDING,
    REASON_NO_SELF_CONSUMPTION_BASELINE,
)
from tests.test_translations import EXPECTED_OPTIONS_FIELDS

TRANSLATIONS = Path(__file__).parent.parent / "custom_components" / "alpha_ems_manager"
ECONOMICS = "options.step.economics"
SENSOR_PREFIX = "entity.sensor."
REASON_PREFIX = "selector.unavailable_reason.options."
FINANCE_SENSORS = (
    SENSOR_NET_RETURN_AFTER_WEAR,
    SENSOR_PAYBACK_TOTAL,
    SENSOR_PAYBACK_BATTERY,
    SENSOR_PAYBACK_BOILER,
    SENSOR_PAYBACK_PV,
    SENSOR_PAYBACK_HEAT_PUMP,
    SENSOR_SAVINGS_VS_NO_BATTERY,
    SENSOR_SAVINGS_VS_SELF_CONSUMPTION,
)
NEW_INVESTMENT_FIELDS = (
    CONF_BOILER_INVESTMENT_EUR,
    CONF_PV_INVESTMENT_EUR,
    CONF_HEAT_PUMP_INVESTMENT_EUR,
)

EXPECTED_KEYS: tuple[str, ...] = (
    "options.step.economics.title",
    "options.step.economics.description",
    "options.step.economics.data.max_export_kw",
    "options.step.economics.data.named_refusal_no_open_quarter",
    "options.step.economics.data.allow_grid_charging",
    "options.step.economics.data.allow_battery_export",
    "options.step.economics.data.battery_investment_eur",
    "options.step.economics.data.battery_subsidy_eur",
    "options.step.economics.data.other_one_time_credit_eur",
    "options.step.economics.data.battery_investment_date",
    "options.step.economics.data.boiler_investment_eur",
    "options.step.economics.data.pv_investment_eur",
    "options.step.economics.data.heat_pump_investment_eur",
    "options.step.economics.data.battery_investment_require_configured",
    "options.step.economics.data.dwell_run_shift",
    "options.step.economics.data.financial_hold_between_charges",
    "options.step.economics.data.financial_cap_reserve_at_soc",
    "options.step.economics.data.financial_hold_slot_protection",
    "options.step.economics.data.financial_raise_min_benefit_floor",
    "options.step.economics.data.financial_keep_adjacent_hold",
    # #3915: optional main fuse per phase (en and nl texts exist).
    "options.step.economics.data.grid_connection_a_per_phase",
    "options.step.economics.data.grid_phase_power_entity_l1",
    "options.step.economics.data.grid_phase_power_entity_l2",
    "options.step.economics.data.grid_phase_power_entity_l3",
    "options.step.economics.data.clear_grid_connection_a_per_phase",
    "options.step.economics.data.clear_grid_phase_power_entity_l1",
    "options.step.economics.data.clear_grid_phase_power_entity_l2",
    "options.step.economics.data.clear_grid_phase_power_entity_l3",
    "options.step.economics.data_description.grid_connection_a_per_phase",
    "options.step.economics.data_description.grid_phase_power_entity_l1",
    "options.step.economics.data_description.grid_phase_power_entity_l2",
    "options.step.economics.data_description.grid_phase_power_entity_l3",
    "options.step.economics.data_description.clear_grid_connection_a_per_phase",
    "options.step.economics.data_description.clear_grid_phase_power_entity_l1",
    "options.step.economics.data_description.clear_grid_phase_power_entity_l2",
    "options.step.economics.data_description.clear_grid_phase_power_entity_l3",
    "options.step.economics.data_description.max_export_kw",
    "options.step.economics.data_description.named_refusal_no_open_quarter",
    "options.step.economics.data_description.allow_grid_charging",
    "options.step.economics.data_description.allow_battery_export",
    "options.step.economics.data_description.battery_investment_eur",
    "options.step.economics.data_description.battery_subsidy_eur",
    "options.step.economics.data_description.other_one_time_credit_eur",
    "options.step.economics.data_description.battery_investment_date",
    "options.step.economics.data_description.boiler_investment_eur",
    "options.step.economics.data_description.pv_investment_eur",
    "options.step.economics.data_description.heat_pump_investment_eur",
    "options.step.economics.data_description.battery_investment_require_configured",
    "options.step.economics.data_description.dwell_run_shift",
    "options.step.economics.data_description.financial_hold_between_charges",
    "options.step.economics.data_description.financial_cap_reserve_at_soc",
    "options.step.economics.data_description.financial_hold_slot_protection",
    "options.step.economics.data_description.financial_raise_min_benefit_floor",
    "options.step.economics.data_description.financial_keep_adjacent_hold",
    "entity.sensor.net_return_after_wear.name",
    "entity.sensor.payback_total.name",
    "entity.sensor.payback_battery.name",
    "entity.sensor.payback_boiler.name",
    "entity.sensor.payback_pv.name",
    "entity.sensor.payback_boiler.state.not_applicable_shadow",
    "entity.sensor.payback_heat_pump.state.not_applicable_shadow",
    "entity.sensor.payback_heat_pump.name",
    "entity.sensor.savings_vs_no_battery.name",
    "entity.sensor.savings_vs_self_consumption.name",
    "selector.unavailable_reason.options.legacy_baseline_pending",
    "selector.unavailable_reason.options.no_self_consumption_baseline",
    "options.step.economics.data.battery_residual_value_percent",
    "options.step.economics.data.battery_expected_life_cycles",
    "options.step.economics.data.marginal_wear_floor",
    "options.step.economics.data.battery_wear_basis",
    "options.step.economics.data.calendar_life_years",
    "options.step.economics.data.battery_warranty_cycles",
    "options.step.economics.data.clear_battery_investment_date",
    "options.step.economics.data.clear_battery_investment_eur",
    "options.step.economics.data.clear_battery_subsidy_eur",
    "options.step.economics.data.clear_boiler_investment_eur",
    "options.step.economics.data.clear_heat_pump_investment_eur",
    "options.step.economics.data.clear_max_export_kw",
    "options.step.economics.data.clear_other_one_time_credit_eur",
    "options.step.economics.data.clear_pv_investment_eur",
    "options.step.economics.data_description.battery_residual_value_percent",
    "options.step.economics.data_description.battery_expected_life_cycles",
    "options.step.economics.data_description.marginal_wear_floor",
    "options.step.economics.data_description.battery_wear_basis",
    "options.step.economics.data_description.calendar_life_years",
    "options.step.economics.data_description.battery_warranty_cycles",
    "options.step.economics.data_description.clear_battery_investment_date",
    "options.step.economics.data_description.clear_battery_investment_eur",
    "options.step.economics.data_description.clear_battery_subsidy_eur",
    "options.step.economics.data_description.clear_boiler_investment_eur",
    "options.step.economics.data_description.clear_heat_pump_investment_eur",
    "options.step.economics.data_description.clear_max_export_kw",
    "options.step.economics.data_description.clear_other_one_time_credit_eur",
    "options.step.economics.data_description.clear_pv_investment_eur",
)

_PLACEHOLDER = re.compile(r"\{[^{}]*\}")
_ENTITY_ID = re.compile(r"\b[a-z_]+\.[a-z0-9_]+\b")
#: Words that look like ``domain.object`` but are file names, units or prose.
_ENTITY_ID_ALLOW: frozenset[str] = frozenset()


def _load(language: str) -> dict[str, Any]:
    return json.loads((TRANSLATIONS / "translations" / f"{language}.json").read_text())


def _get(tree: dict[str, Any], dotted: str) -> Any:
    node: Any = tree
    for part in dotted.split("."):
        node = node[part]
    return node


def _leaves(node: Any, prefix: str) -> list[str]:
    """Dotted paths of the string leaves under ``prefix``, in file order."""
    if isinstance(node, dict):
        return [p for k, v in node.items() for p in _leaves(v, f"{prefix}.{k}")]
    return [prefix]


def _placeholders(text: str) -> set[str]:
    return set(_PLACEHOLDER.findall(text))


def derived_keys(en: dict[str, Any]) -> set[str]:
    """The finance keys the merged code references, read from the code and en.json."""
    keys = set(_leaves(_get(en, ECONOMICS), ECONOMICS))
    for sensor in FINANCE_SENSORS:
        keys |= set(_leaves(en["entity"]["sensor"][sensor], f"{SENSOR_PREFIX}{sensor}"))
    keys.add(f"{REASON_PREFIX}{REASON_NO_SELF_CONSUMPTION_BASELINE}")
    keys.add(f"{REASON_PREFIX}{REASON_LEGACY_BASELINE_PENDING}")
    return keys


@pytest.mark.parametrize("language", ["en", "nl"])
def test_every_pinned_key_is_a_non_empty_string(language):
    tree = _load(language)
    for key in EXPECTED_KEYS:
        value = _get(tree, key)
        assert isinstance(value, str) and value.strip(), (language, key)


def test_placeholders_are_identical_in_en_and_nl():
    en, nl = _load("en"), _load("nl")
    for key in EXPECTED_KEYS:
        assert _placeholders(_get(en, key)) == _placeholders(_get(nl, key)), key


def test_expected_keys_equal_the_keys_the_code_references():
    en = _load("en")
    pinned = set(EXPECTED_KEYS)
    assert len(pinned) == len(EXPECTED_KEYS), "duplicate key in EXPECTED_KEYS"
    derived = derived_keys(en)
    assert derived - pinned == set(), "referenced by the code, not pinned"
    assert pinned - derived == set(), "pinned, but not found in the code"


def test_economics_texts_cover_exactly_the_schema_fields():
    en = _load("en")
    step = _get(en, ECONOMICS)
    fields = set(EXPECTED_OPTIONS_FIELDS["economics"])
    assert set(step["data"]) == fields
    assert set(step["data_description"]) == fields
    assert set(NEW_INVESTMENT_FIELDS) <= fields


def test_new_texts_keep_the_same_key_order_in_en_and_nl():
    en, nl = _load("en"), _load("nl")
    assert _leaves(_get(en, ECONOMICS), ECONOMICS) == _leaves(
        _get(nl, ECONOMICS), ECONOMICS
    )
    for sensor in FINANCE_SENSORS:
        assert list(en["entity"]["sensor"][sensor]) == list(
            nl["entity"]["sensor"][sensor]
        )


def test_investment_texts_say_that_empty_means_unknown():
    en = _load("en")["options"]["step"]["economics"]["data_description"]
    for field in NEW_INVESTMENT_FIELDS:
        assert "unknown" in en[field] and "not zero" in en[field]


@pytest.mark.parametrize(
    ("language", "stale", "expected"),
    [
        ("en", "Shadow joint plan", ("executed plan", "charge guard")),
        ("nl", "Alleen schaduwplan", ("uitgevoerde plan", "laadbewaking")),
    ],
)
def test_per_phase_connection_help_is_not_shadow_only(language, stale, expected):
    text = _load(language)["options"]["step"]["economics"]["data_description"][
        "grid_connection_a_per_phase"
    ]
    assert stale not in text
    for phrase in expected:
        assert phrase in text


@pytest.mark.parametrize("language", ["en", "nl"])
def test_no_text_contains_an_entity_id(language):
    tree = _load(language)
    for key in EXPECTED_KEYS:
        text = _PLACEHOLDER.sub("", _get(tree, key))
        hits = {m for m in _ENTITY_ID.findall(text) if m not in _ENTITY_ID_ALLOW}
        assert not hits, (language, key, hits)


def test_the_entity_id_guard_catches_an_entity_id():
    assert _ENTITY_ID.findall("see sensor.alpha_ems_battery_return for it")
    assert not _ENTITY_ID.findall(_PLACEHOLDER.sub("", "total {entity.id} EUR"))
