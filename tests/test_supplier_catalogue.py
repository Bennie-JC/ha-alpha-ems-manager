"""Readable labels for the supplier dropdowns; stored values stay the raw ids."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.tariffs.registry import load_registry
from custom_components.alpha_ems_manager.supplier_catalogue import (
    SupplierChoice,
    choices_from_registry,
    readable_name,
)

_REGISTRY = (
    Path(__file__).parent.parent
    / "custom_components"
    / "alpha_ems_manager"
    / "ems"
    / "tariffs"
    / "data"
    / "registry.json"
)
_PROFILES = load_registry(json.loads(_REGISTRY.read_text())).profiles


def test_positional_construction_and_value_are_unchanged() -> None:
    choice = SupplierChoice("a", "b")
    assert choice.value == "a/b"
    assert choice.label == "A - B"


def test_label_replaces_separators_and_title_cases() -> None:
    assert SupplierChoice("acme", "dynamic").label == "Acme - Dynamic"
    assert SupplierChoice("my_supplier", "fixed-1y").label == "My Supplier - Fixed 1Y"
    assert readable_name("a__b--c") == "A B C"


@pytest.mark.parametrize(
    "profile", _PROFILES, ids=lambda p: f"{p.supplier_id}/{p.contract_id}"
)
def test_every_registry_profile_has_a_title_cased_label(profile) -> None:
    choice = SupplierChoice(profile.supplier_id, profile.contract_id)
    assert choice.label
    assert choice.label == (
        f"{readable_name(profile.supplier_id)} - {readable_name(profile.contract_id)}"
    )
    assert choice.value == f"{profile.supplier_id}/{profile.contract_id}"


def test_choices_are_sorted_by_label_then_value() -> None:
    today = date(2026, 12, 13)
    choices = choices_from_registry(
        load_registry(json.loads(_REGISTRY.read_text())), today
    )
    keys = [(c.label, c.value) for c in choices]
    assert keys == sorted(keys)
