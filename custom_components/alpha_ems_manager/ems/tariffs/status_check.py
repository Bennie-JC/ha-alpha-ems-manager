"""Daily status of the active supplier's profile for the next calendar year.

Pure Python: no Home Assistant imports, no clock, no network. The caller hands
in the profile timeline, the statutory rules and the local date. The evaluated
year is always ``local year + 1`` (on 2027-01-01 it is 2028). Names only, never
amounts; a gap is never turned into 0.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from .registry import Registry
from .rule_status import tariff_rule_statuses
from .rules import CONFIRMED, DUTCH_RULES, RuleSet
from .terms import UserTerms, field_status, resolve
from .timeline import ProfileTimeline

PROFILE_READY = "ready"
PROFILE_NO_PROFILE = "no_profile"
PROFILE_NO_SUPPLIER = "no_supplier"

_STATUTORY_OK = frozenset({CONFIRMED, "override"})

BLOCK_NONE = "none"
BLOCK_PROFILE_UNCONFIRMED = "profile_unconfirmed"
BLOCK_KIND_MISSING = "kind_missing"
BLOCK_KIND_UNCONFIRMED = "kind_unconfirmed"


def block_reason(
    missing: tuple[str, ...], unconfirmed: tuple[str, ...], profile_pending: bool
) -> str:
    """Why next year is not ready: kind_missing > kind_unconfirmed > profile.

    ``profile_pending`` comes from ``Resolution.pending`` of ``resolve()``, the
    same confirmation rule (user or catalogue) the tariff gate uses. A statutory
    field that is not confirmed does not change the reason (``none``).
    """
    if missing:
        return BLOCK_KIND_MISSING
    if unconfirmed:
        return BLOCK_KIND_UNCONFIRMED
    if profile_pending:
        return BLOCK_PROFILE_UNCONFIRMED
    return BLOCK_NONE


@dataclass(frozen=True, slots=True)
class TariffStatusCheck:
    """Result of one daily check (frozen)."""

    checked_local_date: date
    year: int
    supplier_id: str
    contract_id: str
    profile_status: str
    missing_kinds: tuple[str, ...]
    unconfirmed_kinds: tuple[str, ...]
    condition_pending_kinds: tuple[str, ...]
    statutory_status: tuple[tuple[str, str], ...]
    next_year_ready: bool
    next_year_block_reason: str = BLOCK_NONE

    def as_dict(self) -> dict[str, object]:
        return {
            "checked_local_date": self.checked_local_date.isoformat(),
            "year": self.year,
            "supplier_id": self.supplier_id or None,
            "contract_id": self.contract_id or None,
            "profile_status": self.profile_status,
            "missing_kinds": list(self.missing_kinds),
            "unconfirmed_kinds": list(self.unconfirmed_kinds),
            "condition_pending_kinds": list(self.condition_pending_kinds),
            "statutory_status": dict(self.statutory_status),
            "next_year_ready": self.next_year_ready,
            "next_year_block_reason": self.next_year_block_reason,
        }


def next_year_start(local_today: date) -> date:
    """First day of the year after ``local_today``'s local year."""
    return date(local_today.year + 1, 1, 1)


def _condition_pending(rows: list[dict[str, str]]) -> tuple[str, ...]:
    """Kinds that are unconfirmed only because a user condition is not confirmed."""
    return tuple(
        sorted(
            {
                r["kind"]
                for r in rows
                if r["status"] == "unconfirmed"
                and r.get("reason") == "condition_not_confirmed"
            }
        )
    )


def check_next_year(
    timeline: ProfileTimeline,
    rules: RuleSet = DUTCH_RULES,
    local_today: date | None = None,
) -> TariffStatusCheck:
    """Evaluate the active supplier's profile and the statutory fields of next year."""
    if local_today is None:
        raise ValueError("local_today is required")
    target = next_year_start(local_today)
    statutory = tuple((f.name, f.status) for f in tariff_rule_statuses(rules, target))
    statutory_ok = all(state in _STATUTORY_OK for _, state in statutory)
    if (
        timeline.registry is None
        or not timeline.supplier_id
        or not timeline.contract_id
    ):
        return TariffStatusCheck(
            local_today, target.year, timeline.supplier_id, timeline.contract_id,
            PROFILE_NO_SUPPLIER, (), (), (), statutory, False,
        )  # fmt: skip
    resolution = timeline.at_local_date(target)
    # A profile valid on the date but not yet confirmed by the user is the one
    # that matters for next year; otherwise the resolved profile.
    profile = resolution.pending or resolution.profile
    if profile is None:
        return TariffStatusCheck(
            local_today, target.year, timeline.supplier_id, timeline.contract_id,
            PROFILE_NO_PROFILE, (), (), (), statutory, False,
        )  # fmt: skip
    rows = (field_status(profile, timeline.user_terms) or {}).get("fields", [])
    missing = tuple(sorted({r["kind"] for r in rows if r["status"] == "missing"}))
    unconfirmed = tuple(
        sorted({r["kind"] for r in rows if r["status"] == "unconfirmed"})
    )
    pending = _condition_pending(rows)
    profile_pending = resolution.pending is not None
    return TariffStatusCheck(
        local_today, target.year, timeline.supplier_id, timeline.contract_id,
        PROFILE_READY, missing, unconfirmed, pending, statutory,
        not missing and not unconfirmed and not profile_pending and statutory_ok,
        block_reason(missing, unconfirmed, profile_pending),
    )  # fmt: skip


@dataclass(frozen=True, slots=True)
class SupplierNextYear:
    """Next-year readiness of one catalogue supplier contract (frozen)."""

    supplier_id: str
    contract_id: str
    profile_status: str
    missing_kinds: tuple[str, ...]
    unconfirmed_kinds: tuple[str, ...]
    condition_pending_kinds: tuple[str, ...]
    next_year_ready: bool
    next_year_block_reason: str = BLOCK_NONE

    def as_dict(self) -> dict[str, object]:
        return {
            "supplier_id": self.supplier_id,
            "contract_id": self.contract_id,
            "profile_status": self.profile_status,
            "missing_kinds": list(self.missing_kinds),
            "unconfirmed_kinds": list(self.unconfirmed_kinds),
            "condition_pending_kinds": list(self.condition_pending_kinds),
            "next_year_ready": self.next_year_ready,
            "next_year_block_reason": self.next_year_block_reason,
        }


def check_all_suppliers(
    registry: Registry | None,
    rules: RuleSet = DUTCH_RULES,
    local_today: date | None = None,
    user_terms: UserTerms | None = None,
) -> tuple[SupplierNextYear, ...]:
    """Next-year status of every supplier contract in the catalogue.

    Same field logic and year rule (local year + 1) as ``check_next_year``;
    names only, never amounts. A contract without a profile for that year is
    ``no_profile`` and never ready. Ready also needs confirmed statutory fields.
    """
    if local_today is None:
        raise ValueError("local_today is required")
    if registry is None:
        return ()
    terms = user_terms if user_terms is not None else UserTerms()
    target = next_year_start(local_today)
    statutory_ok = all(
        f.status in _STATUTORY_OK for f in tariff_rule_statuses(rules, target)
    )
    pairs = sorted({(p.supplier_id, p.contract_id) for p in registry.profiles})
    out: list[SupplierNextYear] = []
    for supplier, contract in pairs:
        resolution = resolve(registry, terms, supplier, contract, target)
        profile = resolution.pending or resolution.profile
        if profile is None:
            out.append(
                SupplierNextYear(
                    supplier, contract, PROFILE_NO_PROFILE, (), (), (), False
                )
            )
            continue
        rows = (field_status(profile, terms) or {}).get("fields", [])
        missing = tuple(sorted({r["kind"] for r in rows if r["status"] == "missing"}))
        unconfirmed = tuple(
            sorted({r["kind"] for r in rows if r["status"] == "unconfirmed"})
        )
        profile_pending = resolution.pending is not None
        out.append(
            SupplierNextYear(
                supplier,
                contract,
                PROFILE_READY,
                missing,
                unconfirmed,
                _condition_pending(rows),
                not missing
                and not unconfirmed
                and not profile_pending
                and statutory_ok,
                block_reason(missing, unconfirmed, profile_pending),
            )
        )
    return tuple(out)
