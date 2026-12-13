"""Classifier runner: fills the ``InstallationProfile`` from a snapshot.

Each classifier is a pure function ``(RegistrySnapshot) -> dict`` of profile
fields. Later classifier issues add one entry to ``CLASSIFIERS``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..profile import InstallationProfile
from ..snapshot import RegistrySnapshot
from .grid_pv import classify_grid_pv

Classifier = Callable[[RegistrySnapshot], dict[str, Any]]

# One line per classifier; results are merged into one profile.
CLASSIFIERS: tuple[Classifier, ...] = (classify_grid_pv,)


def run_classifiers(snapshot: RegistrySnapshot) -> InstallationProfile:
    """Run every classifier and return the combined profile."""
    fields: dict[str, Any] = {}
    for classifier in CLASSIFIERS:
        fields.update(classifier(snapshot))
    return InstallationProfile(**fields)


__all__ = ["CLASSIFIERS", "Classifier", "run_classifiers"]
