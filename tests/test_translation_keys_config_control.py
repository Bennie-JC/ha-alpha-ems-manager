"""Control mode, permit and energy device list texts exist in en and nl."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager import config_flow

TRANSLATIONS = (
    Path(__file__).parents[1]
    / "custom_components"
    / "alpha_ems_manager"
    / "translations"
)
LANGUAGES = ("en", "nl")
STEPS = ("control_mode", "energy")

#: The energy page names its fields ``device_<index>`` without an upper bound in
#: the code, so the translated range is pinned here (indexes 0 up to this
#: count). A dashboard with more devices than this has untranslated fields.
MAX_ENERGY_DEVICES = 20

_PERMITS = (
    "permit_battery",
    "permit_ev",
    "permit_boiler",
    "permit_airco",
    "permit_pv_curtail",
)
# Default-off execution and plan options that share the control-mode step
# (e.g. #4582 execution_single_authority); their texts are pinned too.
_OPTION_FIELDS = (
    "execution_single_authority",
    "execution_stop_on_live_hold",
    "execution_stop_wait_dispatch_inactive",
    "dispatch_readback_settle",
    "execution_post_stop_peak_shadow",
    "execution_hold_after_charge_stop",
    "execution_open_row_refresh",
    "open_row_for_published_grid_charge",
    "open_row_after_campaign_boundary",
    "execution_carry_within_soc_step",
    "plan_rows_suppress_charge_near_full",
    "start_cooldown_after_stage_a_hold_exempt",
    "export_running_quarter_row",
    "deadman_review_after_stop_guard",
    "execution_safe_start_order",
    "boiler_release_on_gate_close",
    "plan_quarter_start_soc_anchor",
    "plan_charge_keep_min_price_advantage",
)
_FIELDS = ("control_mode", *_PERMITS, *_OPTION_FIELDS, "airco_devices")


def _step_keys(
    step: str, fields: tuple[str, ...], data_only: tuple[str, ...] = ()
) -> tuple[str, ...]:
    keys = [f"options.step.{step}.title", f"options.step.{step}.description"]
    keys += [f"options.step.{step}.data.{f}" for f in (*fields, *data_only)]
    keys += [f"options.step.{step}.data_description.{f}" for f in fields]
    return tuple(keys)


_DEVICE_FIELDS = tuple(f"device_{i}" for i in range(MAX_ENERGY_DEVICES))
EXPECTED_KEYS: tuple[str, ...] = (
    *_step_keys("control_mode", _FIELDS),
    *_step_keys(
        "energy",
        ("energy_prefill_sources", *_DEVICE_FIELDS),
        data_only=("device_role",),
    ),
    "selector.control_mode.options.off",
    "selector.control_mode.options.trial",
    "selector.control_mode.options.active",
)

_PLACEHOLDER = re.compile(r"\{[a-z_0-9]+\}")
_ENTITY_ID = re.compile(r"\b[a-z_]+\.[a-z0-9_]+\b")
_ALLOWED = {"en.json", "nl.json"}


def _load(lang: str) -> dict:
    return json.loads((TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"))


def _get(catalog: dict, dotted: str):
    node = catalog
    for part in dotted.split("."):
        node = node[part]
    return node


def _flatten(node, prefix: str = "") -> dict[str, str]:
    if isinstance(node, dict):
        out: dict[str, str] = {}
        for k, v in node.items():
            out.update(_flatten(v, f"{prefix}.{k}" if prefix else k))
        return out
    return {prefix: node}


def _code_keys_in_catalog(catalog: dict) -> set[str]:
    keys: set[str] = set()
    for step in STEPS:
        for path in _flatten(catalog["options"]["step"][step], f"options.step.{step}"):
            keys.add(path)
    for path in _flatten(catalog["selector"]["control_mode"], "selector.control_mode"):
        keys.add(path)
    return keys


@pytest.mark.parametrize("lang", LANGUAGES)
def test_every_pinned_key_is_a_non_empty_string(lang):
    catalog = _load(lang)
    for key in EXPECTED_KEYS:
        value = _get(catalog, key)
        assert isinstance(value, str) and value.strip(), f"{lang}:{key}"


def test_placeholders_are_equal_in_both_languages():
    en, nl = _load("en"), _load("nl")
    for key in EXPECTED_KEYS:
        assert set(_PLACEHOLDER.findall(_get(en, key))) == set(
            _PLACEHOLDER.findall(_get(nl, key))
        ), key


@pytest.mark.parametrize("lang", LANGUAGES)
def test_pinned_keys_equal_the_keys_under_the_component_steps(lang):
    assert set(EXPECTED_KEYS) == _code_keys_in_catalog(_load(lang))
    assert len(set(EXPECTED_KEYS)) == len(EXPECTED_KEYS)


@pytest.mark.parametrize("lang", LANGUAGES)
def test_no_text_contains_an_entity_id(lang):
    catalog = _load(lang)
    for key in EXPECTED_KEYS:
        text = _PLACEHOLDER.sub("", _get(catalog, key))
        found = [m for m in _ENTITY_ID.findall(text) if m not in _ALLOWED]
        assert not found, f"{lang}:{key}: {found}"


def test_control_mode_form_fields_are_the_pinned_fields():
    schema = config_flow._control_mode_schema(lambda key, default: default)
    assert tuple(str(marker) for marker in schema.schema) == _FIELDS
    assert config_flow._PERMIT_KEYS == _PERMITS


@pytest.mark.parametrize("lang", LANGUAGES)
def test_every_control_mode_field_has_data_and_description(lang):
    step = _load(lang)["options"]["step"]["control_mode"]
    for field in _FIELDS:
        assert step["data"][field].strip()
        assert step["data_description"][field].strip()


@pytest.mark.parametrize("lang", LANGUAGES)
def test_every_energy_device_field_is_translated(lang):
    step = _load(lang)["options"]["step"]["energy"]
    for index in range(MAX_ENERGY_DEVICES):
        field = f"device_{index}"
        assert step["data"][field].strip(), field
        assert step["data_description"][field].strip(), field


def test_energy_device_entries_are_the_same_set_in_both_languages():
    sets = {}
    for lang in LANGUAGES:
        step = _load(lang)["options"]["step"]["energy"]
        sets[lang] = (
            {k for k in step["data"] if re.fullmatch(r"device_\d+", k)},
            {k for k in step["data_description"] if re.fullmatch(r"device_\d+", k)},
        )
    assert sets["en"] == sets["nl"]
    assert sets["en"][0] == sets["en"][1] == set(_DEVICE_FIELDS)


def test_key_order_is_equal_in_both_languages():
    en, nl = _load("en"), _load("nl")
    for step in STEPS:
        for section in ("data", "data_description"):
            assert list(en["options"]["step"][step][section]) == list(
                nl["options"]["step"][step][section]
            ), (step, section)
