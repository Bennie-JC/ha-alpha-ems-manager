"""Recovery-timeout and gate-pending fallback texts exist in en and nl."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.const import NG_FALLBACK_REASON_OPTIONS

TRANSLATIONS = (
    Path(__file__).parents[1]
    / "custom_components"
    / "alpha_ems_manager"
    / "translations"
)
LANGUAGES = ("en", "nl")
BLOCK = "entity.sensor.ng_fallback_reason"

#: The states added with the recovery timeout and the first-action gate, plus
#: the cause attributes the timed-out state publishes.
EXPECTED_KEYS = (
    f"{BLOCK}.state.recovery_timed_out",
    f"{BLOCK}.state.gate_pending",
    f"{BLOCK}.state_attributes.ok_solves.name",
    f"{BLOCK}.state_attributes.reloads.name",
    f"{BLOCK}.state_attributes.last_failure.name",
)
NEW_STATES = ("recovery_timed_out", "gate_pending")

_PLACEHOLDER = re.compile(r"\{[^{}]*\}")
_ENTITY_ID = re.compile(r"\b[a-z_]+\.[a-z0-9_]+\b")


def _load(language: str) -> dict:
    return json.loads((TRANSLATIONS / f"{language}.json").read_text(encoding="utf-8"))


def _get(data: dict, dotted: str):
    node = data
    for part in dotted.split("."):
        node = node[part]
    return node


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


def test_pinned_keys_equal_the_keys_the_code_publishes():
    """A published state or attribute missing from the tuple fails here."""
    block = _get(_load("en"), BLOCK)
    found = {f"{BLOCK}.state.{s}" for s in NEW_STATES if s in block["state"]}
    found |= {
        f"{BLOCK}.state_attributes.{name}.name" for name in block["state_attributes"]
    }
    assert found == set(EXPECTED_KEYS)
    # The states come from the code's option list, not from the file alone.
    assert set(NEW_STATES) <= set(NG_FALLBACK_REASON_OPTIONS)


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_published_state_is_translated(language):
    states = _get(_load(language), BLOCK)["state"]
    assert set(NEW_STATES) <= set(states)


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("key", EXPECTED_KEYS)
def test_no_text_contains_an_entity_id(language, key):
    text = _PLACEHOLDER.sub("", _get(_load(language), key))
    assert not _ENTITY_ID.search(text)
