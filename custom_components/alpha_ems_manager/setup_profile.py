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

from .const import (
    CONF_BATTERY_CAPACITY_KWH,
    CONF_EV_PLANNING_ENABLED,
    CONF_GRID_POWER_ENTITY,
    MAX_BATTERY_CAPACITY_KWH,
    MIN_BATTERY_CAPACITY_KWH,
)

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


#: Items below this confidence are asked again in the missing-data step.
MISSING_CONFIDENCE_THRESHOLD = 0.5
#: Confidence from which an item is worded "high"; below the threshold: "low".
HIGH_CONFIDENCE = 0.8

CONFIDENCE_LABELS: dict[str, dict[str, str]] = {
    "en": {"high": "high", "medium": "medium", "low": "low"},
    "nl": {"high": "hoog", "medium": "gemiddeld", "low": "laag"},
}


def confidence_label(confidence: float) -> str:
    """Return the wording (high, medium or low) for a confidence value."""
    if confidence >= HIGH_CONFIDENCE:
        return "high"
    if confidence >= MISSING_CONFIDENCE_THRESHOLD:
        return "medium"
    return "low"


@dataclass(frozen=True)
class ItemSpec:
    """Where a profile item is stored and how the missing step asks for it."""

    storage_key: str
    kind: str  # "number", "boolean" or "power_entity"
    minimum: float = 0.0
    maximum: float = 0.0
    step: float = 0.1
    unit: str = ""


#: Profile item (category, key) -> flat storage key and input kind.
ITEM_SPECS: dict[tuple[str, str], ItemSpec] = {
    ("grid", "connection_kw"): ItemSpec(
        "grid_connection_kw", "number", 0.1, 100.0, 0.1, "kW"
    ),
    ("grid", "power_entity"): ItemSpec(CONF_GRID_POWER_ENTITY, "power_entity"),
    ("solar", "peak_kw"): ItemSpec("pv_peak_kw", "number", 0.1, 100.0, 0.1, "kW"),
    ("battery", "capacity_kwh"): ItemSpec(
        CONF_BATTERY_CAPACITY_KWH,
        "number",
        MIN_BATTERY_CAPACITY_KWH,
        MAX_BATTERY_CAPACITY_KWH,
        0.1,
        "kWh",
    ),
    ("ev", "present"): ItemSpec(CONF_EV_PLANNING_ENABLED, "boolean"),
}

#: Items the wizard expects; one that the profile lacks is asked for.
EXPECTED_ITEMS: tuple[tuple[str, str], ...] = (
    ("grid", "connection_kw"),
    ("solar", "peak_kw"),
    ("battery", "capacity_kwh"),
    ("ev", "present"),
)


def item_id(category: str, key: str) -> str:
    """Return the stable id used for an item in form fields."""
    return f"{category}_{key}"


def spec_for(category: str, key: str) -> ItemSpec:
    """Return the item spec; an unknown item gets a generic text-free box."""
    return ITEM_SPECS.get(
        (category, key),
        ItemSpec(f"profile_{category}_{key}", "number", 0.0, 100000.0, 0.1, ""),
    )


def missing_items(
    profile: InstallationProfile,
    rejected: frozenset[tuple[str, str]] | set[tuple[str, str]] = frozenset(),
    threshold: float = MISSING_CONFIDENCE_THRESHOLD,
) -> list[tuple[str, str]]:
    """Return (category, key) of items that are absent, uncertain or rejected."""
    by_key = {(i.category, i.key): i for i in profile.items}
    wanted = list(EXPECTED_ITEMS)
    wanted += [k for k in by_key if k not in wanted]
    out: list[tuple[str, str]] = []
    for ck in wanted:
        item = by_key.get(ck)
        if item is None or item.confidence < threshold or ck in rejected:
            out.append(ck)
    return out
