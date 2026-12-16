"""The shared value labels are defined once and pinned here."""

from __future__ import annotations

from custom_components.alpha_ems_manager.ems.insight import value_labels
from custom_components.alpha_ems_manager.ems.insight.value_labels import (
    VALUE_LABELS,
    not_computed,
)


def test_label_set_is_pinned() -> None:
    assert VALUE_LABELS == ("measured", "derived", "model", "not computed")
    assert (
        value_labels.LABEL_MEASURED,
        value_labels.LABEL_DERIVED,
        value_labels.LABEL_MODEL,
        value_labels.LABEL_NOT_COMPUTED,
    ) == VALUE_LABELS


def test_not_computed_carries_the_reason() -> None:
    assert not_computed("no_counter") == {
        "label": "not computed",
        "reason": "no_counter",
    }
