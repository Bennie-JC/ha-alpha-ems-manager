"""Device repair texts (uncertain device role) exist in en and nl."""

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


ROOTS = ("issues.device_function_unconfirmed",)

EXPECTED_KEYS = (
    "issues.device_function_unconfirmed.title",
    "issues.device_function_unconfirmed.fix_flow.step.confirm.title",
    "issues.device_function_unconfirmed.fix_flow.step.confirm.description",
    "issues.device_function_unconfirmed.fix_flow.step.confirm.data.role",
    "issues.device_function_unconfirmed.fix_flow.abort.entry_not_found",
    "issues.device_function_unconfirmed.fix_flow.abort.invalid_role",
)
