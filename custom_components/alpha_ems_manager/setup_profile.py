"""Installation profile for the guided setup wizard.

``get_profile`` returns the installation profile from a module-level provider.
The default provider is real discovery (``discovery_profile``); a test may
install the synthetic ``stub_profile`` explicitly through ``set_profile_provider``.
"""

from __future__ import annotations

import logging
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
DISCOVERY_SOURCE = "discovery"

_LOGGER = logging.getLogger(__name__)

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
    #: Safety-critical items are asked unless discovery is ``certain``.
    safety_critical: bool = False
    #: Where the value came from: ``found``, ``learned`` or ``unconfirmed``.
    origin: str = "found"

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
    #: Detected source sensors as ``(option key, entity id)`` pairs. They are
    #: stored by the summary step, outside the item categories.
    sources: tuple[tuple[str, str], ...] = ()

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
        ),
        # A complete synthetic detection includes the grid meter.
        sources=((CONF_GRID_POWER_ENTITY, "sensor.stub_grid_power"),),
    )


ProfileProvider = Callable[[HomeAssistant], InstallationProfile]

#: Discovery confidence -> wizard confidence (``uncertain`` is asked again).
_CONFIDENCE_VALUE = {"certain": 1.0, "likely": 0.7, "uncertain": 0.3}


#: Items whose wrong value is unsafe: asked unless discovery is ``certain``.
SAFETY_CRITICAL_ITEMS: frozenset[tuple[str, str]] = frozenset(
    {
        ("battery", "capacity_kwh"),
        ("grid", "connection_kw"),
        ("grid", "power_entity"),
    }
)


def _item(category: str, key: str, found: Any) -> ProfileItem:
    """Convert one ``Discovered`` value into a wizard item."""
    kind = str(getattr(found.source, "kind", "") or "")
    if kind == "unconfirmed" or getattr(found, "needs_confirmation", False):
        origin = "unconfirmed"
    elif kind in ("history", "learned"):
        origin = "learned"
    else:
        origin = "found"
    return ProfileItem(
        category,
        key,
        found.value,
        _CONFIDENCE_VALUE.get(str(found.confidence), 0.3),
        DISCOVERY_SOURCE,
        safety_critical=(category, key) in SAFETY_CRITICAL_ITEMS
        or bool(getattr(found, "safety_critical", False)),
        origin=origin,
    )


def item_is_asked(item: ProfileItem) -> bool:
    """True when the wizard must ask about ``item``.

    A ``certain`` item is never asked; a ``likely`` one only when it is
    safety-critical; an ``uncertain`` one always.
    """
    if item.confidence >= _CONFIDENCE_VALUE["certain"]:
        return False
    if item.confidence >= _CONFIDENCE_VALUE["likely"]:
        return item.safety_critical or (item.category, item.key) in (
            SAFETY_CRITICAL_ITEMS
        )
    return True


def _present(category: str) -> ProfileItem:
    return ProfileItem(category, "present", True, 1.0, DISCOVERY_SOURCE)


def _sum_found(infos: Any, attr: str) -> Any:
    """Return a ``Discovered`` total over ``infos`` (lowest confidence), or None."""
    found = [getattr(i, attr) for i in infos if getattr(i, attr) is not None]
    if not found:
        return None
    weakest = min(found, key=lambda d: d.confidence.rank)
    return type(weakest)(
        value=sum(d.value for d in found),
        confidence=weakest.confidence,
        source=weakest.source,
    )


def _convert(found: Any) -> InstallationProfile:
    """Convert a discovery ``InstallationProfile`` into the wizard's type."""
    items: list[ProfileItem] = []
    meter = found.grid_meter
    if meter is not None:
        if meter.connection_limit_kw is not None:
            items.append(_item("grid", "connection_kw", meter.connection_limit_kw))
        if meter.power_entity is not None:
            items.append(_item("grid", "power_entity", meter.power_entity))
    if found.pv:
        peak = _sum_found(found.pv, "peak_kwp")
        if peak is not None:
            items.append(_item("solar", "peak_kw", peak))
        elif any(p.power_entity is not None or p.string_refs for p in found.pv):
            items.append(_present("solar"))
    if found.batteries:
        capacity = _sum_found(found.batteries, "capacity_kwh_net")
        if capacity is not None:
            items.append(_item("battery", "capacity_kwh", capacity))
        else:
            items.append(_present("battery"))
    if found.evs or found.chargers:
        items.append(_present("ev"))
    if found.climate or found.boilers:
        items.append(_present("heating"))
    if found.ups:
        items.append(_present("outage"))
    from .option_suggestions import detected_source_entities

    return InstallationProfile(
        items=tuple(items), sources=tuple(detected_source_entities(found).items())
    )


def discovery_profile(hass: HomeAssistant) -> InstallationProfile:
    """Return the profile read from the Home Assistant registries.

    Only categories that were actually found become items; nothing found (or
    any error inside discovery) gives an empty profile, so a config flow never
    raises and never shows invented detections.
    """
    try:
        # Local import: discovery imports nothing from the wizard, keep it lazy.
        from .ems.discovery.classify import run_classifiers
        from .ems.discovery.reader import read_snapshot

        return _convert(run_classifiers(read_snapshot(hass)))
    except Exception:  # discovery must never break a flow
        _LOGGER.warning("Installation discovery failed; assuming nothing detected")
        return InstallationProfile()


async def _async_history_days(hass: HomeAssistant, profile: Any) -> dict[str, int]:
    """Recorded days per price-source candidate; read-only, ``{}`` on any problem."""
    refs = [p.ref for p in profile.price_sources]
    if not refs:
        return {}
    try:
        from homeassistant.util import dt as dt_util

        from .ems.discovery.history import build_history_evidence
        from .ems.discovery.reader import build_own_context
        from .option_suggestions import SIGN_HISTORY_HOURS, async_read_history

        history = await async_read_history(hass, refs)
        end = dt_util.utcnow().timestamp()
        start = end - SIGN_HISTORY_HOURS * 3600
        evidence = build_history_evidence(
            history, refs, start, end, build_own_context(hass)
        )
    except Exception:  # history is optional evidence
        _LOGGER.debug("Discovery history unavailable", exc_info=True)
        return {}
    return {ref: ev.days for ref, ev in evidence.items()}


async def async_discovery_snapshot_profile(hass: HomeAssistant) -> Any:
    """Return the discovery ``InstallationProfile`` for the coordinator.

    This is the classifier output (not the wizard type). Any discovery error is
    logged and replaced by an empty profile, so setup never raises here.
    """
    # Local import: discovery imports nothing from the wizard, keep it lazy.
    from .ems.discovery.profile import InstallationProfile as DiscoveryProfile

    try:
        from .ems.discovery.classify import run_classifiers
        from .ems.discovery.reader import async_read_snapshot

        snapshot = await async_read_snapshot(hass)
        profile = run_classifiers(snapshot)
        days = await _async_history_days(hass, profile)
        if days:
            from .ems.discovery.classify.misc import HistoryAvailability

            profile = run_classifiers(snapshot, HistoryAvailability(days))
        return profile
    except Exception:  # discovery must never break setup
        _LOGGER.warning("Installation discovery failed; using an empty profile")
        return DiscoveryProfile()


_provider: ProfileProvider = discovery_profile


def set_profile_provider(provider: ProfileProvider | None) -> None:
    """Swap the provider; ``None`` restores the discovery default."""
    global _provider
    _provider = provider or discovery_profile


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


#: Wording for where a value came from and for the roles that are asked.
ORIGIN_LABELS: dict[str, dict[str, str]] = {
    "en": {
        "found": "found",
        "learned": "learned",
        "unconfirmed": "unconfirmed",
        "asked": "please confirm",
    },
    "nl": {
        "found": "gevonden",
        "learned": "geleerd",
        "unconfirmed": "onbevestigd",
        "asked": "graag bevestigen",
    },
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


#: Items the wizard cannot do without and that have no safe default. Battery
#: capacity and grid connection are confirmed in the safety step; solar peak
#: (no PV) and EV presence (no EV) default safely and stay editable in options.
REQUIRED_ITEMS: tuple[tuple[str, str], ...] = (("grid", "power_entity"),)


def required_missing_items(
    profile: InstallationProfile,
    rejected: frozenset[tuple[str, str]] | set[tuple[str, str]] = frozenset(),
    threshold: float = MISSING_CONFIDENCE_THRESHOLD,
) -> list[tuple[str, str]]:
    """Return the items the missing step must ask for.

    That is every item the user rejected plus each required item that is not
    detected (as a confident item or as a detected source) and has no safe
    default. A complete detection returns an empty list.
    """
    by_key = {(i.category, i.key): i for i in profile.items}
    source_keys = {key for key, _entity in profile.sources}

    def undetected(ck: tuple[str, str]) -> bool:
        item = by_key.get(ck)
        weak = item is None or item.confidence < threshold
        return weak and spec_for(*ck).storage_key not in source_keys

    out = [
        ck
        for ck in missing_items(profile, rejected, threshold)
        if ck in rejected or (ck in REQUIRED_ITEMS and undetected(ck))
    ]
    out += [ck for ck in REQUIRED_ITEMS if ck not in out and undetected(ck)]
    return out
