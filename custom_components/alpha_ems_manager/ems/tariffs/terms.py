"""User terms and confirmation state for supplier profiles (pure Python).

Nothing here imports Home Assistant. ``UserTerms`` holds what the user told us
about their own contract; ``resolve`` decides which registry profile the
calculator may use and whether the user must confirm something first. A new
profile version or an unconfirmed component is never applied silently.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any

from .registry import (
    COMPONENT_KINDS,
    FEED_IN_PER_KWH_KINDS,
    Component,
    Profile,
    Registry,
    profile_at,
)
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
class ProfileConfirmation:
    """What the user confirmed for ONE profile, keyed by (version, valid_from).

    ``components`` lists the kinds of unconfirmed catalogue components the user
    confirmed as they stand; ``conditions`` the bonus conditions they confirmed.
    Nothing here carries over to another profile, so confirming the profile of
    one year never confirms the profile of the next.
    """

    version: int
    valid_from: date
    components: frozenset[str] = field(default_factory=frozenset)
    conditions: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        for kind in self.components:
            if kind not in COMPONENT_KINDS:
                raise ValueError(f"confirmed components has unknown kind {kind!r}")

    @property
    def key(self) -> tuple[int, date]:
        return (self.version, self.valid_from)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "valid_from": self.valid_from.isoformat(),
            "components": sorted(self.components),
            "conditions": sorted(self.conditions),
        }

    @classmethod
    def from_dict(cls, data: Any) -> ProfileConfirmation:
        if not isinstance(data, Mapping):
            raise ValueError(f"confirmation must be an object, got {data!r}")
        version = data.get("version")
        if isinstance(version, bool) or not isinstance(version, int):
            raise ValueError(
                f"confirmation version must be an integer, got {version!r}"
            )
        raw_from = data.get("valid_from")
        try:
            valid_from = date.fromisoformat(raw_from)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            raise ValueError(
                f"confirmation valid_from must be an ISO date, got {raw_from!r}"
            ) from None
        return cls(
            version=version,
            valid_from=valid_from,
            components=frozenset(_str_list(data.get("components", []), "components")),
            conditions=frozenset(_str_list(data.get("conditions", []), "conditions")),
        )


@dataclass(frozen=True, slots=True)
class ProfileOverrides:
    """The user's own component values for ONE profile (version, valid_from).

    An override never applies to another profile: a value entered for the
    profile of one year must not fill a gap in the profile of the next.
    """

    version: int
    valid_from: date
    values: tuple[tuple[str, float], ...] = ()
    # VAT basis the user typed per kind; a kind without an entry keeps the
    # catalogue component's own ``incl_vat``.
    incl_vat: tuple[tuple[str, bool], ...] = ()

    def __post_init__(self) -> None:
        for kind, value in self.values:
            if kind not in COMPONENT_KINDS:
                raise ValueError(f"overrides has unknown kind {kind!r}")
            _number(value, f"overrides.{kind}")
        for kind, flag in self.incl_vat:
            if kind not in COMPONENT_KINDS:
                raise ValueError(f"overrides incl_vat has unknown kind {kind!r}")
            _bool(flag, f"overrides.incl_vat.{kind}")

    @property
    def key(self) -> tuple[int, date]:
        return (self.version, self.valid_from)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "version": self.version,
            "valid_from": self.valid_from.isoformat(),
            "values": dict(self.values),
        }
        if self.incl_vat:
            out["incl_vat"] = dict(self.incl_vat)
        return out

    @classmethod
    def from_dict(cls, data: Any) -> ProfileOverrides:
        if not isinstance(data, Mapping):
            raise ValueError(f"profile overrides must be an object, got {data!r}")
        version = data.get("version")
        if isinstance(version, bool) or not isinstance(version, int):
            raise ValueError(f"overrides version must be an integer, got {version!r}")
        raw_from = data.get("valid_from")
        try:
            valid_from = date.fromisoformat(raw_from)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            raise ValueError(
                f"overrides valid_from must be an ISO date, got {raw_from!r}"
            ) from None
        return cls(
            version,
            valid_from,
            _override_values(data.get("values", {})),
            _incl_vat_values(data.get("incl_vat", {})),
        )


def _incl_vat_values(raw: Any) -> tuple[tuple[str, bool], ...]:
    if not isinstance(raw, Mapping):
        raise ValueError(f"overrides incl_vat must be an object, got {raw!r}")
    return tuple(
        sorted((str(k), _bool(v, f"overrides.incl_vat.{k}")) for k, v in raw.items())
    )


def _override_values(raw: Any) -> tuple[tuple[str, float], ...]:
    if not isinstance(raw, Mapping):
        raise ValueError(f"overrides must be an object, got {raw!r}")
    values = tuple(
        sorted((str(k), _number(v, f"overrides.{k}")) for k, v in raw.items())
    )
    for kind, _ in values:
        if kind not in COMPONENT_KINDS:
            raise ValueError(f"overrides has unknown kind {kind!r}")
    return values


def _str_list(raw: Any, name: str) -> list[str]:
    if not isinstance(raw, list | tuple | set | frozenset) or not all(
        isinstance(c, str) and c for c in raw
    ):
        raise ValueError(f"{name} must be a list of strings, got {raw!r}")
    return list(raw)


def _legacy_confirmation(
    data: Mapping[str, Any],
    registry: Registry | None,
    supplier_id: str,
    contract_id: str,
    today: date | None,
) -> ProfileConfirmation | None:
    """Turn the stored pre-scoping keys into a confirmation, or drop them.

    The old data carried a bare version and global lists but no date, so the
    version is attached to the profile of that version valid today. Without a
    registry or such a profile the data is dropped: unconfirmed is the safe side.
    """
    version = data.get("confirmed_profile_version")
    if version is None:
        return None
    if isinstance(version, bool) or not isinstance(version, int):
        raise ValueError(
            f"confirmed_profile_version must be an integer or null, got {version!r}"
        )
    components = frozenset(
        _str_list(data.get("confirmed_components", []), "confirmed_components")
    )
    conditions = frozenset(
        _str_list(data.get("confirmed_conditions", []), "confirmed_conditions")
    )
    if registry is None or today is None:
        return None
    current = profile_at(registry, supplier_id, contract_id, today)
    if current is None or current.version != version:
        return None
    return ProfileConfirmation(version, current.valid_from, components, conditions)


def _legacy_overrides(
    values: tuple[tuple[str, float], ...],
    registry: Registry | None,
    supplier_id: str,
    contract_id: str,
    today: date | None,
) -> tuple[ProfileOverrides, ...]:
    """Attach stored flat overrides to the profile valid today, or drop them.

    Without a registry or such a profile the values are dropped rather than
    applied to a profile they were not entered for.
    """
    if not values or registry is None or today is None:
        return ()
    current = profile_at(registry, supplier_id, contract_id, today)
    if current is None:
        return ()
    return (ProfileOverrides(current.version, current.valid_from, values),)


@dataclass(frozen=True, slots=True)
class UserTerms:
    """The user's own contract terms.

    ``profile_overrides`` holds the user's own component values (a personal
    discount or deviating markup), one entry per profile; an override counts as
    confirmed for that profile only, see ``ProfileOverrides``.
    ``confirmations`` holds what the user confirmed, one entry per profile
    (version and valid_from); see ``ProfileConfirmation``.
    """

    profile_overrides: tuple[ProfileOverrides, ...] = ()
    slim_terugleveren: bool = False
    smart_battery_bonus: bool = False
    yearly_volume_kwh: float | None = None
    confirmations: tuple[ProfileConfirmation, ...] = ()

    def __post_init__(self) -> None:
        if len({o.key for o in self.profile_overrides}) != len(self.profile_overrides):
            raise ValueError("profile_overrides has a duplicate profile")

    def overrides_for(self, profile: Profile | None) -> tuple[tuple[str, float], ...]:
        """The overrides entered for exactly this profile, else empty."""
        if profile is None:
            return ()
        for item in self.profile_overrides:
            if item.key == (profile.version, profile.valid_from):
                return item.values
        return ()

    def incl_vat_for(self, profile: Profile | None) -> tuple[tuple[str, bool], ...]:
        """The VAT basis chosen per overridden kind for this profile, else empty."""
        if profile is None:
            return ()
        for item in self.profile_overrides:
            if item.key == (profile.version, profile.valid_from):
                return item.incl_vat
        return ()

    def with_overrides(
        self,
        profile: Profile,
        values: tuple[tuple[str, float], ...],
        incl_vat: tuple[tuple[str, bool], ...] = (),
    ) -> UserTerms:
        """Replace the overrides of ``profile``; other profiles stay untouched."""
        key = (profile.version, profile.valid_from)
        kept = tuple(o for o in self.profile_overrides if o.key != key)
        if values:
            kept_kinds = {k for k, _ in values}
            flags = tuple(sorted(f for f in incl_vat if f[0] in kept_kinds))
            kept = (*kept, ProfileOverrides(*key, tuple(sorted(values)), flags))
        return replace(self, profile_overrides=tuple(sorted(kept, key=lambda o: o.key)))

    def confirmation_for(self, profile: Profile | None) -> ProfileConfirmation | None:
        """The confirmation of exactly this profile, else ``None``."""
        if profile is None:
            return None
        for conf in self.confirmations:
            if conf.key == (profile.version, profile.valid_from):
                return conf
        return None

    def is_confirmed(self, profile: Profile | None) -> bool:
        """Confirmed by the user, or by the catalogue for every blocking kind."""
        return self.confirmation_for(profile) is not None or (
            catalogue_confirms_profile(profile)
        )

    def components_for(self, profile: Profile | None) -> frozenset[str]:
        conf = self.confirmation_for(profile)
        return conf.components if conf else frozenset()

    def conditions_for(self, profile: Profile | None) -> frozenset[str]:
        conf = self.confirmation_for(profile)
        return conf.conditions if conf else frozenset()

    def with_confirmation(
        self, profile: Profile, confirmation: ProfileConfirmation | None
    ) -> UserTerms:
        """Replace (or, with ``None``, remove) the confirmation of ``profile``.

        Confirmations of other profiles stay untouched.
        """
        key = (profile.version, profile.valid_from)
        kept = tuple(c for c in self.confirmations if c.key != key)
        if confirmation is not None:
            if confirmation.key != key:
                raise ValueError("confirmation does not belong to this profile")
            kept = (*kept, confirmation)
        return replace(self, confirmations=tuple(sorted(kept, key=lambda c: c.key)))

    def confirm_profile(
        self,
        profile: Profile,
        confirm_components: Iterable[str],
        confirmed_conditions: Iterable[str] = (),
    ) -> UserTerms:
        """Store the confirmation of ``profile`` (shared by every confirming path).

        Only kinds that are still unconfirmed in ``profile`` are kept, so a
        caller can never confirm a component the profile does not list. The
        confirmation is bound to this profile's version and ``valid_from``.
        """
        wanted = set(confirm_components)
        return self.with_confirmation(
            profile,
            ProfileConfirmation(
                version=profile.version,
                valid_from=profile.valid_from,
                components=frozenset(
                    kind for kind in unconfirmed_kinds(profile) if kind in wanted
                ),
                conditions=frozenset(confirmed_conditions),
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_overrides": [o.to_dict() for o in self.profile_overrides],
            "slim_terugleveren": self.slim_terugleveren,
            "smart_battery_bonus": self.smart_battery_bonus,
            "yearly_volume_kwh": self.yearly_volume_kwh,
            "confirmations": [c.to_dict() for c in self.confirmations],
        }

    @classmethod
    def from_dict(
        cls,
        data: Any,
        *,
        registry: Registry | None = None,
        supplier_id: str = "",
        contract_id: str = "",
        today: date | None = None,
    ) -> UserTerms:
        """Parse stored terms; the keyword arguments serve the legacy migration."""
        if not isinstance(data, Mapping):
            raise ValueError(f"user terms must be an object, got {data!r}")
        raw_over = data.get("overrides", {})
        if not isinstance(raw_over, Mapping):
            raise ValueError(f"overrides must be an object, got {raw_over!r}")
        flat_overrides = _override_values(raw_over)
        volume = data.get("yearly_volume_kwh")
        if volume is not None:
            volume = _number(volume, "yearly_volume_kwh")
            if volume < 0:
                raise ValueError(f"yearly_volume_kwh must be >= 0, got {volume!r}")
        if "confirmations" in data:
            raw_confs = data["confirmations"]
            if not isinstance(raw_confs, list | tuple):
                raise ValueError(f"confirmations must be a list, got {raw_confs!r}")
            confs = tuple(ProfileConfirmation.from_dict(c) for c in raw_confs)
        else:
            legacy = _legacy_confirmation(
                data, registry, supplier_id, contract_id, today
            )
            confs = () if legacy is None else (legacy,)
        if len({c.key for c in confs}) != len(confs):
            raise ValueError("confirmations has a duplicate profile")
        if "profile_overrides" in data:
            raw_po = data["profile_overrides"]
            if not isinstance(raw_po, list | tuple):
                raise ValueError(f"profile_overrides must be a list, got {raw_po!r}")
            scoped = tuple(ProfileOverrides.from_dict(o) for o in raw_po)
        else:
            scoped = _legacy_overrides(
                flat_overrides, registry, supplier_id, contract_id, today
            )
        return cls(
            profile_overrides=tuple(sorted(scoped, key=lambda o: o.key)),
            slim_terugleveren=_bool(
                data.get("slim_terugleveren", False), "slim_terugleveren"
            ),
            smart_battery_bonus=_bool(
                data.get("smart_battery_bonus", False), "smart_battery_bonus"
            ),
            yearly_volume_kwh=volume,
            confirmations=tuple(sorted(confs, key=lambda c: c.key)),
        )


@dataclass(frozen=True, slots=True)
class Resolution:
    """Profile the calculator may use and whether the user must confirm."""

    profile: Profile | None
    needs_confirmation: bool
    reasons: tuple[str, ...]
    #: Profile valid on the date but not confirmed; ``profile`` may then be an
    #: older confirmed one kept for display only. Assessment blocks on it.
    pending: Profile | None = None
    #: Whether the confirmation state blocks the tariff gate. ``None`` means
    #: "not set" (hand-built resolutions) and falls back to
    #: ``needs_confirmation``; ``needs_confirmation`` and ``reasons`` stay the
    #: informational "something awaits confirmation" notice.
    blocks_gate: bool | None = None

    @property
    def gate_blocking(self) -> bool:
        """True when the confirmation state must block trading."""
        if self.blocks_gate is None:
            return self.needs_confirmation
        return self.blocks_gate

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


def _confirmed_fallback(
    registry: Registry, supplier_id: str, contract_id: str, terms: UserTerms
) -> Profile | None:
    """Newest registry profile the user confirmed, if the registry still holds it."""
    best: Profile | None = None
    for profile in registry.profiles:
        if (
            profile.supplier_id == supplier_id
            and profile.contract_id == contract_id
            and terms.is_confirmed(profile)
            and (best is None or profile.valid_from > best.valid_from)
        ):
            best = profile
    return best


def _apply(profile: Profile, terms: UserTerms) -> tuple[Profile, list[str], list[str]]:
    """Apply overrides and bonus gating; return profile, reasons, blocking reasons.

    The blocking reasons are the subset about decision-relevant kinds.
    """
    overrides = dict(terms.overrides_for(profile))
    vat_basis = dict(terms.incl_vat_for(profile))
    reasons: list[str] = []
    blocking: list[str] = []
    used: list[Component] = []
    confirmed_conditions = terms.conditions_for(profile)
    confirmed_components = terms.components_for(profile)
    for comp in profile.components:
        if comp.kind in overrides:
            used.append(
                replace(
                    comp,
                    value=overrides[comp.kind],
                    confirmed=True,
                    incl_vat=vat_basis.get(comp.kind, comp.incl_vat),
                )
            )
            continue
        if comp.condition is not None and comp.condition not in (confirmed_conditions):
            continue  # bonus without a confirmed condition never counts
        if not comp.confirmed:
            if comp.kind in confirmed_components and comp.value is not None:
                used.append(replace(comp, confirmed=True))
                continue
            reason = f"component {comp.kind} is unconfirmed"
            reasons.append(reason)
            if is_decision_relevant(comp.kind):
                blocking.append(reason)
        used.append(comp)
    return replace(profile, components=tuple(used)), reasons, blocking


def resolve(
    registry: Registry,
    terms: UserTerms,
    supplier_id: str,
    contract_id: str,
    local_date: date,
) -> Resolution:
    """Decide which profile may be used on ``local_date``.

    A profile (version and valid_from) without its own confirmation needs
    confirmation; until then the newest confirmed profile is used while the
    registry still holds it, else no profile.
    """
    current = profile_at(registry, supplier_id, contract_id, local_date)
    if current is None:
        return Resolution(None, False, ("no profile valid on this date",))
    if terms.is_confirmed(current):
        profile, reasons, blocking = _apply(current, terms)
        return Resolution(
            profile, bool(reasons), tuple(reasons), blocks_gate=bool(blocking)
        )
    reasons = [
        f"profile version {current.version} valid from {current.valid_from} "
        "is not confirmed"
    ]
    old = _confirmed_fallback(registry, supplier_id, contract_id, terms)
    if old is None:
        return Resolution(None, True, tuple(reasons), current, blocks_gate=True)
    applied, extra, _ = _apply(old, terms)
    return Resolution(applied, True, tuple(reasons + extra), current, blocks_gate=True)


#: Kinds that never block trading when unconfirmed: fixed monthly amounts and
#: the conditional (one-off style) bonus. They are shown as a notice and are
#: never counted as 0. Every other kind, including an unknown one, is
#: decision-relevant. Energy tax and VAT are statutory rules, not components;
#: they keep blocking through ``assessment._statutory_status``.
NON_BLOCKING_KINDS = frozenset(
    {"fixed_monthly", "feed_in_fee_fixed_month", "feed_in_bonus"}
)
#: The registry kinds that decide the LP prices: the purchase markup and every
#: per-kWh feed-in kind except the conditional bonus.
DECISION_RELEVANT_KINDS = frozenset({"purchase_markup"} | FEED_IN_PER_KWH_KINDS) - (
    NON_BLOCKING_KINDS
)


def is_decision_relevant(kind: str) -> bool:
    """True for every kind except the non-blocking ones (unknown kinds block)."""
    return kind not in NON_BLOCKING_KINDS


def unconfirmed_kinds(
    profile: Profile | None, decision_relevant: bool | None = None
) -> tuple[str, ...]:
    """Kinds of the unconfirmed components of ``profile`` (sorted, no amounts).

    ``decision_relevant`` True keeps only the kinds that block trading, False
    only the non-blocking ones, None (default) all of them.
    """
    if profile is None:
        return ()
    return tuple(
        sorted(
            {
                c.kind
                for c in profile.components
                if not c.confirmed
                and (
                    decision_relevant is None
                    or is_decision_relevant(c.kind) == decision_relevant
                )
            }
        )
    )


def catalogue_confirms_profile(profile: Profile | None) -> bool:
    """True when the catalogue alone confirms every decision-relevant kind.

    Needs at least one decision-relevant component, none of them unconfirmed,
    missing or conditional. Non-blocking kinds (fixed monthly amounts, the
    conditional bonus) do not matter here.
    """
    if profile is None:
        return False
    relevant = [c for c in profile.components if is_decision_relevant(c.kind)]
    if not relevant or unconfirmed_kinds(profile, decision_relevant=True):
        return False
    return all(
        c.confirmed
        and c.value is not None
        and c.status != "missing"
        and c.condition is None
        for c in relevant
    )


def field_status(profile: Profile | None, terms: UserTerms) -> dict[str, Any] | None:
    """Per-field status of ``profile``: what is confirmed, missing or unconfirmed.

    One row per component with its kind, a status and where the value comes
    from. Resolution order per field: a user override (confirmed, because the
    user entered it) over a confirmed catalogue value; anything else stays
    ``unconfirmed`` (a value that is not confirmed, or a bonus whose condition
    the user did not confirm) or ``missing`` (no value in the catalogue). It
    never carries an amount and never turns a gap into 0. A component the
    catalogue does not confirm but the user did reports ``source`` ``user``.
    Each row also has a ``reason`` (``override``, ``catalogue_confirmed``,
    ``user_confirmed``, ``missing_value``,
    ``value_not_confirmed`` or ``condition_not_confirmed``) that says why.
    ``None`` without a profile.
    """
    if profile is None:
        return None
    overrides = dict(terms.overrides_for(profile))
    confirmed_components = terms.components_for(profile)
    confirmed_conditions = terms.conditions_for(profile)
    rows: list[dict[str, str]] = []
    for comp in profile.components:
        if comp.kind in overrides:
            status, source, reason = "confirmed", "override", "override"
        elif comp.value is None or comp.status == "missing":
            status, source, reason = "missing", "catalogue", "missing_value"
        elif not comp.confirmed and comp.kind not in confirmed_components:
            status, source, reason = "unconfirmed", "catalogue", "value_not_confirmed"
        elif comp.condition is not None and comp.condition not in confirmed_conditions:
            status, source = "unconfirmed", "catalogue"
            reason = "condition_not_confirmed"
        elif not comp.confirmed:
            # only reachable when the user confirmed this kind (checked above)
            status, source, reason = "confirmed", "user", "user_confirmed"
        else:
            status, source = "confirmed", "catalogue"
            reason = "catalogue_confirmed"
        rows.append(
            {"kind": comp.kind, "status": status, "source": source, "reason": reason}
        )
    return {
        "version": profile.version,
        "profile_confirmed": terms.is_confirmed(profile),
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
