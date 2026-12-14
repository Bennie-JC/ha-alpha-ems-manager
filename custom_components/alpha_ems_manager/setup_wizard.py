"""State and step router of the guided setup wizard (pure, no Home Assistant)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .setup_profile import InstallationProfile

#: Fixed order of the guided steps.
STEP_ORDER: tuple[str, ...] = (
    "welcome",
    "detected",
    "safety",
    "missing",
    "supplier",
    "supplier_terms",
    "preferences",
    "summary",
)

#: Steps that always run; the others only when they have something to ask.
ALWAYS_STEPS: frozenset[str] = frozenset({"welcome", "summary"})


@dataclass
class WizardState:
    """Draft data, the detected profile and the steps still to run."""

    profile: InstallationProfile
    draft: dict[str, Any] = field(default_factory=dict)
    remaining: list[str] = field(default_factory=list)
    rejected: set[tuple[str, str]] = field(default_factory=set)


def remaining_steps(needed: set[str] | frozenset[str]) -> list[str]:
    """Return the ordered steps to run: welcome, summary and the needed ones."""
    return [s for s in STEP_ORDER if s in ALWAYS_STEPS or s in needed]


def next_step(remaining: list[str], current: str) -> str:
    """Return the step after ``current`` in ``remaining`` (summary is last)."""
    if current in remaining:
        index = remaining.index(current) + 1
        if index < len(remaining):
            return remaining[index]
        return remaining[-1]
    for step in remaining:
        if STEP_ORDER.index(step) > STEP_ORDER.index(current):
            return step
    return "summary"
