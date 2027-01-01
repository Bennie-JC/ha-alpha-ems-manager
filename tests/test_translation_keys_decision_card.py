"""Decision card, fallback state and next-change attribute texts (en and nl).

Derived with `grep -rnE 'ng_decision_reason|ng_fallback_reason|ng_next_action'
custom_components/alpha_ems_manager --include=*.py`: the sensor keys are
declared in `const.py` and `sensor.py`; the states are the option tuples of
`const.py`; the attributes come from `sensor.py`.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

TRANSLATIONS = (
    Path(__file__).parents[1]
    / "custom_components"
    / "alpha_ems_manager"
    / "translations"
)
LANGUAGES = ("en", "nl")
SENSOR = "entity.sensor"

#: Components covered by this guard (the attribute blocks of the next-change and
#: decision-explanation sensors belong to it as well).
PREFIXES = tuple(
    f"{SENSOR}.{name}"
    for name in (
        "ng_decision_reason",
        "ng_fallback_reason",
        "ng_next_action",
        "ng_decision_explanation",
    )
)
#: Owned by the recovery-timeout guard (`test_translation_keys_fallback_reasons`).
EXCLUDED = (
    f"{SENSOR}.ng_fallback_reason.state.recovery_timed_out",
    f"{SENSOR}.ng_fallback_reason.state.gate_pending",
    f"{SENSOR}.ng_fallback_reason.state_attributes.",
)

EXPECTED_KEYS = (
    "entity.sensor.ng_decision_reason.name",
    "entity.sensor.ng_decision_reason.state.charge_cheap_vs_future",
    "entity.sensor.ng_decision_reason.state.charge_pv_surplus",
    "entity.sensor.ng_decision_reason.state.discharge_high_price",
    "entity.sensor.ng_decision_reason.state.self_consume_flat_price",
    "entity.sensor.ng_decision_reason.state.hold_value_above_price",
    "entity.sensor.ng_decision_reason.state.hold_no_spread",
    "entity.sensor.ng_decision_reason.state.curtail_negative_price",
    "entity.sensor.ng_decision_reason.state.curtail_export_limit",
    "entity.sensor.ng_decision_reason.state.curtail_no_room",
    "entity.sensor.ng_decision_reason.state.limited_by_soc_bound",
    "entity.sensor.ng_decision_reason.state.blocked_unconfirmed_tariffs",
    "entity.sensor.ng_decision_reason.state.reserve_recovery_buy",
    "entity.sensor.ng_decision_reason.state.precautionary_buy_blocked",
    "entity.sensor.ng_decision_reason.state.purchase_without_reason",
    "entity.sensor.ng_decision_reason.state.reserve_source_fresh",
    "entity.sensor.ng_decision_reason.state.reserve_source_last_good",
    "entity.sensor.ng_decision_reason.state.reserve_source_fallback",
    "entity.sensor.ng_decision_reason.state.lp_not_steering",
    "entity.sensor.ng_decision_reason.state.holding_benefit",
    "entity.sensor.ng_decision_reason.state.held_at_reserve",
    "entity.sensor.ng_decision_reason.state.hold_not_executed_no_benefit",
    "entity.sensor.ng_decision_reason.state.hold_not_executed_write_budget",
    "entity.sensor.ng_decision_reason.state.below_minimum_delivery",
    "entity.sensor.ng_decision_reason.state.below_reserve",
    "entity.sensor.ng_fallback_reason.name",
    "entity.sensor.ng_fallback_reason.state.none",
    "entity.sensor.ng_fallback_reason.state.solver_failed",
    "entity.sensor.ng_fallback_reason.state.solver_timeout",
    "entity.sensor.ng_fallback_reason.state.inputs_missing",
    "entity.sensor.ng_fallback_reason.state.not_configured",
    "entity.sensor.ng_fallback_reason.state.stale_prices",
    "entity.sensor.ng_fallback_reason.state.stale_pv_forecast",
    "entity.sensor.ng_fallback_reason.state.modelled_prices_only",
    "entity.sensor.ng_fallback_reason.state.plan_missing",
    "entity.sensor.ng_fallback_reason.state.recovering",
    "entity.sensor.ng_fallback_reason.state.selector_error",
    "entity.sensor.ng_fallback_reason.state.steering_own",
    "entity.sensor.ng_fallback_reason.state.no_solver",
    "entity.sensor.ng_fallback_reason.state.runner_error",
    "entity.sensor.ng_fallback_reason.state.blocked_unconfirmed_tariffs",
    "entity.sensor.ng_fallback_reason.state.unknown_fallback",
    "entity.sensor.ng_next_action.name",
    "entity.sensor.ng_next_action.state.charge",
    "entity.sensor.ng_next_action.state.discharge",
    "entity.sensor.ng_next_action.state.export",
    "entity.sensor.ng_next_action.state.hold",
    "entity.sensor.ng_next_action.state.native",
    "entity.sensor.ng_next_action.state.curtail",
    "entity.sensor.ng_next_action.state.self_consume",
    "entity.sensor.ng_next_action.state_attributes.held_at_reserve.name",
    "entity.sensor.ng_next_action.state_attributes.readback_age_s.name",
    "entity.sensor.ng_next_action.state_attributes.recovery.name",
    "entity.sensor.ng_next_action.state_attributes.recovery_reason.name",
    "entity.sensor.ng_decision_explanation.name",
    "entity.sensor.ng_decision_explanation.state_attributes.recovery_mode.name",
    "entity.sensor.ng_decision_explanation.state_attributes.reserve_level.name",
    "entity.sensor.ng_decision_explanation.state_attributes.level_source.name",
    "entity.sensor.ng_decision_explanation.state_attributes.held_at_reserve.name",
)

_PLACEHOLDER = re.compile(r"\{[^{}]*\}")
_ENTITY_ID = re.compile(r"\b[a-z_]+\.[a-z0-9_]+\b")


def _load(language: str) -> dict:
    return json.loads((TRANSLATIONS / f"{language}.json").read_text(encoding="utf-8"))


def _get(data: dict, dotted: str):
    node = data
    for part in dotted.split("."):
        node = node[part]
    return node


def _leaves(node, path: str):
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _leaves(value, f"{path}.{key}")
    else:
        yield path


def _found(language: str) -> set[str]:
    data = _load(language)
    found: set[str] = set()
    for prefix in PREFIXES:
        found |= set(_leaves(_get(data, prefix), prefix))
    return {k for k in found if not k.startswith(EXCLUDED)}


def _placeholders(text: str) -> set[str]:
    return set(_PLACEHOLDER.findall(text))


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("key", EXPECTED_KEYS)
def test_pinned_key_is_a_non_empty_string(language, key):
    text = _get(_load(language), key)
    assert isinstance(text, str) and text.strip()


@pytest.mark.parametrize("key", EXPECTED_KEYS)
def test_placeholders_are_identical_in_en_and_nl(key):
    assert _placeholders(_get(_load("en"), key)) == _placeholders(
        _get(_load("nl"), key)
    )


@pytest.mark.parametrize("language", LANGUAGES)
def test_pinned_keys_equal_the_keys_of_the_component(language):
    """An unpinned key under the component prefixes fails here."""
    assert _found(language) == set(EXPECTED_KEYS)


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("key", EXPECTED_KEYS)
def test_no_text_contains_an_entity_id(language, key):
    text = _PLACEHOLDER.sub("", _get(_load(language), key))
    assert not _ENTITY_ID.search(text)
