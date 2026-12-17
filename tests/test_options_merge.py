"""Unit tests for the keep-on-absent options merge helper."""

from __future__ import annotations

import pytest
import voluptuous as vol
import voluptuous_serialize
from homeassistant.components.diagnostics import REDACTED
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.json import json_dumps

from custom_components.alpha_ems_manager.options_merge import (
    add_clear_fields,
    merge_options,
)

PAGE = ("api_key", "entity", "name")
STORED = {"api_key": "secret", "entity": "sensor.a", "name": "n", "other": 1}


def _merge(user_input, stored=STORED, **kw):
    kw.setdefault("page_keys", PAGE)
    kw.setdefault("clearable", ("entity",))
    return merge_options(stored, user_input, **kw)


def test_absent_keeps_stored():
    assert _merge({}) == STORED


def test_new_value_overwrites():
    assert _merge({"name": "x"})["name"] == "x"


@pytest.mark.parametrize("key", ["api_key", "name"])
def test_empty_string_clears_and_removes(key):
    result = _merge({key: ""})
    assert key not in result
    assert result["other"] == 1


def test_clear_flag_clears_entity():
    result = _merge({"clear_entity": True})
    assert "entity" not in result
    assert "clear_entity" not in result


def test_clear_flag_false_keeps():
    assert _merge({"clear_entity": False}) == STORED


def test_none_on_clear_sets_none():
    result = _merge({"clear_entity": True, "api_key": ""}, none_on_clear=("entity",))
    assert result["entity"] is None
    assert "api_key" not in result


def test_redacted_never_overwrites():
    assert _merge({"api_key": REDACTED})["api_key"] == "secret"


def test_redacted_not_stored_when_absent_in_storage():
    assert "api_key" not in _merge({"api_key": REDACTED}, stored={"other": 1})


def test_off_page_keys_untouched():
    result = _merge({"other": 5, "clear_other": True}, clearable=("entity", "other"))
    assert result["other"] == 1


def test_input_not_mutated():
    stored = dict(STORED)
    _merge({"api_key": ""}, stored=stored)
    assert stored == STORED


def test_add_clear_fields_serialises():
    schema = add_clear_fields(vol.Schema({vol.Optional("entity"): str}), ["entity"])
    out = voluptuous_serialize.convert(schema, custom_serializer=cv.custom_serializer)
    json_dumps(out)
    names = {f["name"] for f in out}
    assert names == {"entity", "clear_entity"}
    assert schema({})["clear_entity"] is False
