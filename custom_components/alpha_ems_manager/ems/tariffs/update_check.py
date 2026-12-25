"""Validation of a downloaded supplier-registry update (pure Python).

No network code and no Home Assistant import: the caller downloads the bytes
and this module only decides accept or reject. Checks, in order: URL
allow-list (when a URL is given), size cap, constant-time sha256 compare
against the pinned value, JSON parse (NaN/Infinity refused), the strict
registry loader, plausibility limits, ``data_version`` growth and the
no-history-rewrite rule. On any failure the bundled registry is returned.
An accepted update always carries ``needs_confirmation`` when it adds or
changes a profile: it is never applied silently.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.parse import urlsplit

from .calculator import FRACTION_UNIT
from .registry import LegalRate, Profile, Registry, load_registry

REGISTRY_UPDATE_HOST = "raw.githubusercontent.com"
MAX_UPDATE_BYTES = 256 * 1024
MAX_RELATIVE_CHANGE = 0.5
# A feed-in fee may lapse completely (e.g. Tibber's sales fee ends 2027-01-01);
# going to exactly 0 is a fee ending, not an implausible jump. Any other change
# of these kinds still follows MAX_RELATIVE_CHANGE.
LAPSING_KINDS = frozenset({"feed_in_fee_per_kwh", "feed_in_fee_fixed_month"})

# Allowed value range per (component kind, unit) (inclusive). Fail closed: a
# pair that is not listed is rejected as out of range, so a new kind or unit
# in a registry update needs this table extended first.
VALUE_LIMITS: dict[tuple[str, str], tuple[float, float]] = {
    ("purchase_markup", "eur_per_kwh"): (0.0, 0.10),
    ("feed_in_markup", "eur_per_kwh"): (0.0, 0.10),
    ("feed_in_markup", FRACTION_UNIT): (0.0, 1.0),
    ("feed_in_fee_per_kwh", "eur_per_kwh"): (0.0, 0.20),
    ("feed_in_bonus", "fraction"): (0.0, 0.20),
    # Published cap per contract year (EUR), not a rate; never priced per kWh.
    ("feed_in_bonus", "eur_per_contract_year_max"): (0.0, 500.0),
    ("feed_in_fee_fixed_month", "eur"): (0.0, 100.0),
    ("fixed_monthly", "eur"): (0.0, 100.0),
}

# Allowed value range per legal-rate kind (inclusive): energy tax in EUR/kWh,
# tax credit in EUR/year, VAT and netting share as fractions.
LEGAL_RATE_LIMITS: dict[str, tuple[float, float]] = {
    "energy_tax": (0.0, 0.5),
    "tax_credit": (0.0, 2000.0),
    "vat": (0.0, 0.5),
    "netting": (0.0, 1.0),
}

# Allowed statutory range per field (inclusive); review every year.
STATUTORY_LIMITS: dict[str, tuple[float, float]] = {
    "energy_tax_eur_kwh": (0.0, 0.20),
    "tax_reduction_eur_year": (0.0, 1500.0),
}

REASON_BAD_URL = "bad_url"
REASON_OVERSIZE = "oversize"
REASON_BAD_HASH = "bad_hash"
REASON_NOT_JSON = "not_json"
REASON_NON_FINITE = "non_finite"
REASON_SCHEMA = "schema_error"
REASON_OUT_OF_RANGE = "out_of_range"
REASON_JUMP = "jump_too_large"
REASON_STALE_VERSION = "data_version_not_higher"
REASON_BEFORE_HISTORY = "valid_from_before_history"
REASON_HISTORY_REWRITE = "history_rewrite"


@dataclass(frozen=True, slots=True)
class UpdateResult:
    accepted: bool
    reason: str | None
    detail: str
    needs_confirmation: bool
    registry: Registry  # the candidate when accepted, else the bundled one
    changed_profiles: tuple[tuple[str, str, date], ...] = ()


def is_allowed_url(url: str) -> bool:
    """True for an https URL whose host is exactly REGISTRY_UPDATE_HOST."""
    if not isinstance(url, str) or any(c.isspace() or ord(c) < 32 for c in url):
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and parts.hostname == REGISTRY_UPDATE_HOST
        and parts.netloc == REGISTRY_UPDATE_HOST
        and parts.username is None
        and parts.password is None
        and port is None
    )


def _reject(bundled: Registry, reason: str, detail: str) -> UpdateResult:
    return UpdateResult(False, reason, detail, False, bundled)


def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-finite number {name}")


def _key(profile: Profile) -> tuple[str, str, date]:
    return (profile.supplier_id, profile.contract_id, profile.valid_from)


def _quarter_start(day: date) -> date:
    return date(day.year, 3 * ((day.month - 1) // 3) + 1, 1)


def _components(profile: Profile) -> dict[tuple[str, str | None, str], float]:
    return {
        (c.kind, c.condition, c.unit): c.value
        for c in profile.components
        if c.value is not None
    }


def _check_limits(candidate: Registry) -> tuple[str, str] | None:
    for p in candidate.profiles:
        for c in p.components:
            if c.value is None:
                continue
            limits = VALUE_LIMITS.get((c.kind, c.unit))
            if limits is None:
                return (
                    REASON_OUT_OF_RANGE,
                    f"{p.supplier_id}/{p.contract_id} {c.kind} has unit "
                    f"{c.unit!r} with no allowed range",
                )
            low, high = limits
            if not low <= c.value <= high:
                return (
                    REASON_OUT_OF_RANGE,
                    f"{p.supplier_id}/{p.contract_id} {c.kind}={c.value} "
                    f"{c.unit} outside {low}..{high}",
                )
    return None


def _check_legal_limits(candidate: Registry) -> tuple[str, str] | None:
    for r in candidate.legal_rates:
        low, high = LEGAL_RATE_LIMITS[r.kind]
        if not low <= r.value <= high:
            return (
                REASON_OUT_OF_RANGE,
                f"legal rate {r.kind} from {r.valid_from} value={r.value} "
                f"outside {low}..{high}",
            )
    return None


def _check_legal_history(
    candidate: Registry, applied: Sequence[LegalRate], today: date
) -> tuple[str, str] | None:
    cand = {(r.kind, r.valid_from): r for r in candidate.legal_rates}
    for old in applied:
        if old.valid_from > today:
            continue  # not started yet: may still be revised
        new = cand.get((old.kind, old.valid_from))
        if new is None or new.valid_to != old.valid_to or new.value != old.value:
            return (
                REASON_HISTORY_REWRITE,
                f"legal rate {old.kind} from {old.valid_from} "
                "was already applied and is changed or removed",
            )
    return None


def _check_statutory(candidate: Registry) -> tuple[str, str] | None:
    for y in candidate.statutory_rules:
        for name, (low, high) in STATUTORY_LIMITS.items():
            value = getattr(y, name)
            if not low <= value <= high:
                return (
                    REASON_OUT_OF_RANGE,
                    f"statutory_rules {y.year} {name}={value} outside {low}..{high}",
                )
    return None


def _check_jumps(candidate: Registry, bundled: Registry) -> tuple[str, str] | None:
    for p in candidate.profiles:
        earlier = [
            b
            for b in bundled.profiles
            if (b.supplier_id, b.contract_id) == (p.supplier_id, p.contract_id)
            and b.valid_from < p.valid_from
        ]
        if not earlier:
            continue
        before = _components(max(earlier, key=lambda b: b.valid_from))
        for comp_key, value in _components(p).items():
            old = before.get(comp_key)
            if old is None or old == 0:
                continue
            if value == 0 and comp_key[0] in LAPSING_KINDS:
                continue
            if abs(value - old) / abs(old) > MAX_RELATIVE_CHANGE:
                return (
                    REASON_JUMP,
                    f"{p.supplier_id}/{p.contract_id} {comp_key[0]} "
                    f"{old} -> {value} exceeds {MAX_RELATIVE_CHANGE:.0%}",
                )
    return None


def _check_history(
    candidate: Registry, applied: Sequence[Profile], today: date
) -> tuple[str, str] | None:
    if not applied:
        return None
    earliest = _quarter_start(min(p.valid_from for p in applied))
    cand = {_key(p): p for p in candidate.profiles}
    for p in candidate.profiles:
        if p.valid_from < earliest:
            return (
                REASON_BEFORE_HISTORY,
                f"{p.supplier_id}/{p.contract_id} valid_from {p.valid_from} "
                f"is before {earliest}",
            )
    for old in applied:
        if old.valid_from > today:
            continue  # not started yet: may still be revised
        new = cand.get(_key(old))
        if (
            new is None
            or new.valid_to != old.valid_to
            or new.components != (old.components)
        ):
            return (
                REASON_HISTORY_REWRITE,
                f"{old.supplier_id}/{old.contract_id} from {old.valid_from} "
                "was already applied and is changed or removed",
            )
    return None


def validate_update(
    candidate_bytes: bytes,
    expected_sha256: str,
    bundled: Registry,
    applied_history: Sequence[Profile],
    today: date,
    url: str | None = None,
    applied_legal_rates: Sequence[LegalRate] = (),
) -> UpdateResult:
    """Validate a downloaded update; return the candidate or the bundled registry."""
    if url is not None and not is_allowed_url(url):
        return _reject(bundled, REASON_BAD_URL, "url is not an allowed https host")
    if not isinstance(candidate_bytes, bytes | bytearray):
        return _reject(bundled, REASON_NOT_JSON, "candidate is not bytes")
    if len(candidate_bytes) > MAX_UPDATE_BYTES:
        return _reject(
            bundled, REASON_OVERSIZE, f"{len(candidate_bytes)} > {MAX_UPDATE_BYTES}"
        )
    digest = hashlib.sha256(candidate_bytes).hexdigest()
    expected = str(expected_sha256).strip().lower()
    if not hmac.compare_digest(digest.encode(), expected.encode()):
        return _reject(
            bundled, REASON_BAD_HASH, "sha256 does not match the pinned hash"
        )
    try:
        doc = json.loads(
            candidate_bytes.decode("utf-8"), parse_constant=_reject_constant
        )
    except ValueError as err:
        text = str(err)
        reason = REASON_NON_FINITE if "non-finite" in text else REASON_NOT_JSON
        return _reject(bundled, reason, text)
    try:
        candidate = load_registry(doc)
    except ValueError as err:
        text = str(err)
        reason = REASON_NON_FINITE if "finite" in text else REASON_SCHEMA
        return _reject(bundled, reason, text)
    if candidate.data_version <= bundled.data_version:
        return _reject(
            bundled,
            REASON_STALE_VERSION,
            f"{candidate.data_version} <= {bundled.data_version}",
        )
    for check in (
        _check_limits(candidate),
        _check_statutory(candidate),
        _check_jumps(candidate, bundled),
        _check_history(candidate, applied_history, today),
        _check_legal_limits(candidate),
        _check_legal_history(candidate, applied_legal_rates, today),
    ):
        if check is not None:
            return _reject(bundled, *check)
    known = {_key(p): p for p in (*bundled.profiles, *applied_history)}
    changed = tuple(
        sorted(
            _key(p)
            for p in candidate.profiles
            if known.get(_key(p)) is None or known[_key(p)] != p
        )
    )
    return UpdateResult(True, None, "ok", True, candidate, changed)
