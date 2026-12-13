"""Installation profile for the guided setup wizard.

Workstream A (milestone EMS-B62 M1) will detect the installation. Until it
lands, ``get_profile`` returns a synthetic stub through a module-level provider,
so wiring the real detection is a one-line ``set_profile_provider`` swap.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.core import HomeAssistant

CATEGORIES: tuple[str, ...] = ("grid", "solar", "battery", "ev", "heating", "outage")

STUB_SOURCE = "stub"

#: Round placeholder values the stub may use; a test pins this list.
STUB_VALUES: tuple[Any, ...] = (1.0, 2.0, 5.0, 10.0, True, "placeholder")


@dataclass(frozen=True)
class ProfileItem:
    """One detected fact about the installation."""

    category: str
    key: str
    value: Any
    confidence: float
    source: str

    def __post_init__(self) -> None:
        """Reject an unknown category or a confidence outside 0..1."""
        if self.category not in CATEGORIES:
            raise ValueError(f"unknown profile category: {self.category}")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be between 0 and 1")


@dataclass(frozen=True)
class InstallationProfile:
    """Everything detected about the installation, as a flat item tuple."""

    items: tuple[ProfileItem, ...] = ()

    def by_category(self, category: str) -> tuple[ProfileItem, ...]:
        """Return the items of one category."""
        return tuple(item for item in self.items if item.category == category)

    def categories(self) -> tuple[str, ...]:
        """Return the categories that have at least one item, in fixed order."""
        return tuple(c for c in CATEGORIES if self.by_category(c))


def stub_profile() -> InstallationProfile:
    """Return the synthetic stub profile (round values, source ``stub``)."""
    return InstallationProfile(
        items=(
            ProfileItem("grid", "connection_kw", 10.0, 0.5, STUB_SOURCE),
            ProfileItem("solar", "peak_kw", 5.0, 0.5, STUB_SOURCE),
            ProfileItem("battery", "capacity_kwh", 10.0, 0.5, STUB_SOURCE),
            ProfileItem("ev", "present", True, 0.5, STUB_SOURCE),
        )
    )


ProfileProvider = Callable[[HomeAssistant], InstallationProfile]

_provider: ProfileProvider = lambda hass: stub_profile()  # noqa: E731


def set_profile_provider(provider: ProfileProvider | None) -> None:
    """Swap the provider; ``None`` restores the stub."""
    global _provider
    _provider = provider or (lambda hass: stub_profile())


def get_profile(hass: HomeAssistant) -> InstallationProfile:
    """Return the installation profile from the injected provider."""
    return _provider(hass)
