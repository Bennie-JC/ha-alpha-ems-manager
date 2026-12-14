"""The shared provenance type."""

import dataclasses

import pytest

from custom_components.alpha_ems_manager.ems.provenance import SOURCES, Sourced


def test_vocabulary_has_the_five_sources() -> None:
    assert set(SOURCES) == {
        "override",
        "learned",
        "spec",
        "derived",
        "default_unconfirmed",
    }


def test_sourced_is_frozen_and_validates_the_source() -> None:
    s = Sourced(0.9, "spec", None)
    assert (s.value, s.source, s.confidence) == (0.9, "spec", None)
    with pytest.raises(dataclasses.FrozenInstanceError):
        s.value = 1  # type: ignore[misc]
    with pytest.raises(ValueError, match="unknown provenance"):
        Sourced(1, "guess", None)
