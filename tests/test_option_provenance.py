"""Tests for the pure option-provenance helper."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.option_provenance import Origin, origin_for


def test_stored_value_without_record_is_user():
    assert origin_for("k", {"k": 1}, {}, {}, {}) is Origin.USER
    assert origin_for("k", {}, {"k": 1}, {}, {}) is Origin.USER


def test_stored_value_beats_suggestion_and_learned():
    assert origin_for("k", {"k": 1}, {}, {"k": 2}, {"k": 3}) is Origin.USER


def test_unsaved_suggestion_is_unconfirmed():
    assert origin_for("k", {}, {}, {"k": 2}, {}) is Origin.UNCONFIRMED


def test_learned_without_stored_value():
    assert origin_for("k", {}, {}, {"k": 2}, {"k": 3}) is Origin.LEARNED


@pytest.mark.parametrize("origin", ["auto", "learned", "user"])
def test_record_takes_precedence_on_stored_value(origin):
    opts = {"k": 1, "value_origin": {"k": origin}}
    assert origin_for("k", opts, {}, {}, {}) is Origin(origin)


def test_record_for_data_value():
    opts = {"value_origin": {"k": "auto"}}
    assert origin_for("k", opts, {"k": 1}, {}, {}) is Origin.AUTO


def test_record_without_stored_value_is_ignored():
    opts = {"value_origin": {"k": "auto"}}
    assert origin_for("k", opts, {}, {}, {}) is None
    assert origin_for("k", opts, {}, {"k": 1}, {}) is Origin.UNCONFIRMED


@pytest.mark.parametrize(
    "record", [None, "auto", ["k"], 5, {}, {"k": "bogus"}, {"k": None}]
)
def test_malformed_record_falls_back_to_user(record):
    opts = {"k": 1, "value_origin": record}
    assert origin_for("k", opts, {}, {}, {}) is Origin.USER


def test_unknown_key_and_empty_inputs_return_none():
    assert origin_for("k", {}, {}, {}, {}) is None
    assert origin_for("k", None, None, None, None) is None
    assert origin_for("k", {"x": 1}, {"y": 1}, {"z": 1}, {"w": 1}) is None


def test_unconfirmed_never_reported_as_auto_without_record():
    assert origin_for("k", {}, {}, {"k": 1}, {}) is not Origin.AUTO


def test_inputs_not_mutated():
    opts = {"k": 1, "value_origin": {"k": "auto"}}
    before = {"k": 1, "value_origin": {"k": "auto"}}
    origin_for("k", opts, {}, {}, {})
    assert opts == before


def test_origins_text_is_compact_and_capped():
    from custom_components.alpha_ems_manager.option_provenance import (
        Origin,
        origins_text,
    )

    assert origins_text({}) == "-"
    assert origins_text({"a": Origin.AUTO, "b": Origin.USER}) == (
        "automatically found: a; set by you: b"
    )
    long = {f"very_long_key_name_{i}": Origin.USER for i in range(30)}
    assert len(origins_text(long)) <= 120


def test_record_user_origins_only_changed_keys():
    from custom_components.alpha_ems_manager.option_provenance import (
        record_user_origins,
    )

    old = {"a": 1, "b": 2, "gone": 3, "value_origin": {"a": "learned", "gone": "auto"}}
    new = {"a": 1, "b": 5, "c": 7, "value_origin": old["value_origin"]}
    out = record_user_origins(old, new)
    assert out["value_origin"] == {"a": "learned", "b": "user", "c": "user"}
