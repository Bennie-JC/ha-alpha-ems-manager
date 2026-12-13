"""Classifier runner: fills the ``InstallationProfile`` from a snapshot.

Each classifier is a pure function ``(RegistrySnapshot) -> dict`` of profile
fields. Later classifier issues add one entry to ``CLASSIFIERS``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..profile import InstallationProfile
from ..snapshot import RegistrySnapshot
from .battery_inverter import classify_battery_inverter
from .ev_charger import classify_ev_charger
from .grid_pv import classify_grid_pv
from .thermal import classify_thermal

Classifier = Callable[[RegistrySnapshot], dict[str, Any]]

# One line per classifier; results are merged into one profile.
CLASSIFIERS: tuple[Classifier, ...] = (
    classify_grid_pv,
    classify_battery_inverter,
    classify_ev_charger,
    classify_thermal,
)


def run_classifiers(snapshot: RegistrySnapshot) -> InstallationProfile:
    """Run every classifier and return the combined profile."""
    fields: dict[str, Any] = {}
    for classifier in CLASSIFIERS:
        fields.update(classifier(snapshot))
    return InstallationProfile(**fields)


__all__ = ["CLASSIFIERS", "Classifier", "run_classifiers"]
