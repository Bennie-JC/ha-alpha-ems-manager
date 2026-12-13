"""User terms and confirmation state for supplier profiles (pure Python).

Nothing here imports Home Assistant. ``UserTerms`` holds what the user told us
about their own contract; ``resolve`` decides which registry profile the
calculator may use and whether the user must confirm something first. A new
profile version or an unconfirmed component is never applied silently.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any

from .registry import COMPONENT_KINDS, Component, Profile, Registry, profile_at
from .rules import CONFIRMED, DUTCH_RULES, RuleSet, rules_at


def _bool(raw: Any, name: str) -> bool:
    if not isinstance(raw, bool):
        raise ValueError(f"{name} must be true or false, got {raw!r}")
    return raw


def _number(raw: Any, name: str) -> float:
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        raise ValueError(f"{name} must be a number, got {raw!r}")
    if not math.isfinite(raw):
        raise ValueError(f"{name} must be finite, got {raw!r}")
    return float(raw)


@dataclass(frozen=True, slots=True)
class UserTerms:
    """The user's own contract terms.

    ``overrides`` maps a component kind to the user's own value (a personal
    discount or deviating markup). An override counts as confirmed.
    ``confirmed_conditions`` lists the bonus conditions the user confirmed.
    ``confirmed_components`` lists the kinds of unconfirmed catalogue components
    the user confirmed as they stand (an override needs no entry here).
    """

    overrides: tuple[tuple[str, float], ...] = ()
    slim_terugleveren: bool = False
    smart_battery_bonus: bool = False
    yearly_volume_kwh: float | None = None
    confirmed_conditions: frozenset[str] = field(default_factory=frozenset)
    confirmed_profile_version: int | None = None
    confirmed_components: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        for kind in self.confirmed_components:
            if kind not in COMPONENT_KINDS:
                raise ValueError(f"confirmed_components has unknown kind {kind!r}")
        for kind, value in self.overrides:
            if kind not in COMPONENT_KINDS:
                raise ValueError(f"overrides has unknown kind {kind!r}")
            _number(value, f"overrides.{kind}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "overrides": dict(self.overrides),
            "slim_terugleveren": self.slim_terugleveren,
            "smart_battery_bonus": self.smart_battery_bonus,
            "yearly_volume_kwh": self.yearly_volume_kwh,
            "confirmed_conditions": sorted(self.confirmed_conditions),
            "confirmed_profile_version": self.confirmed_profile_version,
            "confirmed_components": sorted(self.confirmed_components),
        }

    @classmethod
    def from_dict(cls, data: Any) -> UserTerms:
        if not isinstance(data, Mapping):
            raise ValueError(f"user terms must be an object, got {data!r}")
        raw_over = data.get("overrides", {})
        if not isinstance(raw_over, Mapping):
            raise ValueError(f"overrides must be an object, got {raw_over!r}")
        overrides = tuple(
            sorted((str(k), _number(v, f"overrides.{k}")) for k, v in raw_over.items())
        )
        volume = data.get("yearly_volume_kwh")
        if volume is not None:
            volume = _number(volume, "yearly_volume_kwh")
            if volume < 0:
                raise ValueError(f"yearly_volume_kwh must be >= 0, got {volume!r}")
        raw_cond = data.get("confirmed_conditions", [])
        if not isinstance(raw_cond, list | tuple | set | frozenset) or not all(
            isinstance(c, str) and c for c in raw_cond
        ):
            raise ValueError(
                f"confirmed_conditions must be a list of strings, got {raw_cond!r}"
            )
        raw_comp = data.get("confirmed_components", [])
        if not isinstance(raw_comp, list | tuple | set | frozenset) or not all(
            isinstance(c, str) and c for c in raw_comp
        ):
            raise ValueError(
                f"confirmed_components must be a list of strings, got {raw_comp!r}"
            )
        version = data.get("confirmed_profile_version")
        if version is not None and (
            isinstance(version, bool) or not isinstance(version, int)
        ):
            raise ValueError(
                f"confirmed_profile_version must be an integer or null, got {version!r}"
            )
        return cls(
            overrides=overrides,
            slim_terugleveren=_bool(
                data.get("slim_terugleveren", False), "slim_terugleveren"
            ),
            smart_battery_bonus=_bool(
                data.get("smart_battery_bonus", False), "smart_battery_bonus"
            ),
            yearly_volume_kwh=volume,
            confirmed_conditions=frozenset(raw_cond),
            confirmed_profile_version=version,
            confirmed_components=frozenset(raw_comp),
        )


@dataclass(frozen=True, slots=True)
class Resolution:
    """Profile the calculator may use and whether the user must confirm."""

    profile: Profile | None
    needs_confirmation: bool
    reasons: tuple[str, ...]

    @property
    def feed_in_fee_fixed_month_eur(self) -> float:
        """Confirmed fixed monthly feed-in fee (EUR); read-only, never per kWh."""
        if self.profile is None:
            return 0.0
        return sum(
            c.value
            for c in self.profile.components
            if c.confirmed and c.kind == "feed_in_fee_fixed_month"
        )


def _profile_version(
    registry: Registry, supplier_id: str, contract_id: str, version: int
) -> Profile | None:
    for profile in registry.profiles:
        if (
            profile.supplier_id == supplier_id
            and profile.contract_id == contract_id
            and profile.version == version
        ):
            return profile
    return None


def _apply(profile: Profile, terms: UserTerms) -> tuple[Profile, list[str]]:
    """Apply overrides and bonus gating; return the profile and reasons."""
    overrides = dict(terms.overrides)
    reasons: list[str] = []
    used: list[Component] = []
    for comp in profile.components:
        if comp.kind in overrides:
            used.append(replace(comp, value=overrides[comp.kind], confirmed=True))
            continue
        if comp.condition is not None and comp.condition not in (
            terms.confirmed_conditions
        ):
            continue  # bonus without a confirmed condition never counts
        if not comp.confirmed:
            if comp.kind in terms.confirmed_components and comp.value is not None:
                used.append(replace(comp, confirmed=True))
                continue
            reasons.append(f"component {comp.kind} is unconfirmed")
        used.append(comp)
    return replace(profile, components=tuple(used)), reasons


def resolve(
    registry: Registry,
    terms: UserTerms,
    supplier_id: str,
    contract_id: str,
    local_date: date,
) -> Resolution:
    """Decide which profile may be used on ``local_date``.

    A profile version other than ``confirmed_profile_version`` needs
    confirmation; until then the last confirmed version is used while the
    registry still holds it, else no profile.
    """
    current = profile_at(registry, supplier_id, contract_id, local_date)
    if current is None:
        return Resolution(None, False, ("no profile valid on this date",))
    confirmed = terms.confirmed_profile_version
    if confirmed == current.version:
        profile, reasons = _apply(current, terms)
        return Resolution(profile, bool(reasons), tuple(reasons))
    reasons = [
        f"profile version {current.version} is not confirmed (confirmed: {confirmed})"
    ]
    old = (
        None
        if confirmed is None
        else _profile_version(registry, supplier_id, contract_id, confirmed)
    )
    if old is None:
        return Resolution(None, True, tuple(reasons))
    applied, extra = _apply(old, terms)
    return Resolution(applied, True, tuple(reasons + extra))


def unconfirmed_kinds(profile: Profile | None) -> tuple[str, ...]:
    """Kinds of the unconfirmed components of ``profile`` (sorted, no amounts)."""
    if profile is None:
        return ()
    return tuple(sorted({c.kind for c in profile.components if not c.confirmed}))


def field_status(profile: Profile | None, terms: UserTerms) -> dict[str, Any] | None:
    """Per-field status of ``profile``: what is confirmed, missing or unconfirmed.

    One row per component with its kind, a status and where the value comes
    from. Resolution order per field: a user override (confirmed, because the
    user entered it) over a confirmed catalogue value; anything else stays
    ``unconfirmed`` (a value that is not confirmed, or a bonus whose condition
    the user did not confirm) or ``missing`` (no value in the catalogue). It
    never carries an amount and never turns a gap into 0. ``None`` without a
    profile.
    """
    if profile is None:
        return None
    overrides = dict(terms.overrides)
    rows: list[dict[str, str]] = []
    for comp in profile.components:
        if comp.kind in overrides:
            status, source = "confirmed", "override"
        elif comp.value is None or comp.status == "missing":
            status, source = "missing", "catalogue"
        elif (not comp.confirmed and comp.kind not in terms.confirmed_components) or (
            comp.condition is not None
            and comp.condition not in terms.confirmed_conditions
        ):
            status, source = "unconfirmed", "catalogue"
        else:
            status, source = "confirmed", "catalogue"
        rows.append({"kind": comp.kind, "status": status, "source": source})
    return {
        "version": profile.version,
        "profile_confirmed": terms.confirmed_profile_version == profile.version,
        "fields": rows,
    }


def uncertain_terms(
    resolution: Resolution | None,
    rule_set: RuleSet = DUTCH_RULES,
    local_date: date | None = None,
) -> tuple[str, ...]:
    """Names of the price inputs that are not confirmed on ``local_date``.

    Unconfirmed profile components (by kind) plus unconfirmed or unknown rule
    values (energy tax, tax reduction) of the year of ``local_date``. Names
    only, never amounts; sorted and without duplicates.
    """
    names = set(unconfirmed_kinds(resolution.profile if resolution else None))
    if local_date is not None:
        year = rules_at(local_date, rule_set)
        for name in ("energy_tax_eur_kwh", "tax_reduction_eur_year"):
            rv = getattr(year, name)
            if rv.status != CONFIRMED or rv.value is None:
                names.add(name)
    return tuple(sorted(names))
