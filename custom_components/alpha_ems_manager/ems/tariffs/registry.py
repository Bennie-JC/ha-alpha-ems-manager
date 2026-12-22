"""Supplier registry: schema, strict loader and date lookup (pure Python).

Nothing here imports Home Assistant. The registry is a JSON document::

    {
        "schema_version": 1,
        "data_version": 7,
        "generated_at": "2026-12-01T08:00:00+00:00",
        "profiles": [
            {
                "supplier_id": "example-energy",
                "contract_id": "dynamic-basic",
                "valid_from": "2026-01-01",
                "valid_to": "2027-01-01",  # exclusive; null or absent = open
                "version": 3,
                "source": {
                    "url": "https://example.invalid/tariffs",
                    "retrieved_at": "2026-11-30",
                    "doc_date": "2026-11-15",
                },
                "resolution": "quarter",  # hour | quarter
                "battery_double_tax": "unknown",  # yes | no | unknown
                "components": [
                    {
                        "kind": "purchase_markup",
                        "value": 0.0187,  # EUR/kWh (EUR/month for fixed kinds)
                        "unit": "eur_per_kwh",
                        "incl_vat": true,
                        "condition": null,
                        "confirmed": true,
                        "note": null,
                    }
                ],
            }
        ],
    }

``schema_version`` is the integer 1; later versions only add optional fields.
Optional profile keys: ``contract_type`` (dynamic | fixed, default dynamic) and
``price_source`` (free text naming the dynamic price integration or day-ahead
feed, default null). Optional component keys: ``status`` (confirmed | missing |
assumed; default derived from ``confirmed``: true -> confirmed, false ->
assumed), ``source_url`` and ``source_date``. An explicit ``status`` of
``confirmed`` requires ``confirmed: true``, an https ``source_url`` and a
``source_date``. ``missing`` requires ``confirmed: false`` and allows
``value: null`` (exposed as ``None``, never read as 0). Energy tax and VAT stay
in ``rules.py``.
``data_version`` is an integer that grows with every data release. Component
kinds: purchase_markup, feed_in_markup, feed_in_fee_per_kwh,
feed_in_fee_fixed_month, feed_in_bonus, fixed_monthly. Every error raised by
the loader is a ``ValueError`` that names the offending field.

Every kind has one direction, defined in ``KIND_DIRECTION`` (read it with
``direction_of``; consumers must not repeat kind string checks for the sign):

- ``compensation``: money the supplier pays per exported kWh (adds to feed-in).
- ``cost``: money the supplier charges per exported kWh (subtracts from feed-in).
- ``conditional_bonus``: compensation that only applies when its ``condition``
  is confirmed (adds to feed-in).
- ``supplier_cost``: margin charged per imported kWh (adds to the import price).
- ``fixed_cost``: a fixed EUR/month charge.

An optional top-level ``statutory_rules`` list holds dated statutory values, one
entry per year: ``year``, ``valid_from`` (default 1 January), ``energy_tax_eur_kwh``,
``tax_reduction_eur_year``, ``status`` (``confirmed`` | ``announced``; confirmed
needs an https ``source_url`` and a ``source_date``, and from 2027 a
``source_quote`` holding the energy tax value) and an optional ``note``.
Files without the block load as before and the constants in ``rules.py`` apply.

Component values are stored as positive magnitudes; the direction carries the
sign. The loader rejects a negative value and the same (kind, condition) pair
twice in one profile.

Schema 2 adds an optional ``legal_rates`` list (kinds ``energy_tax``,
``tax_credit``, ``vat``, ``netting``): each entry has ``value``,
``valid_from``, optional exclusive ``valid_to``, ``source_url`` (https),
``retrieved_at`` and ``status`` (``confirmed`` or ``announced``). A confirmed
entry needs the url and the retrieval date; periods of one kind must not
overlap. Schema 1 documents (no section) still load.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from itertools import pairwise
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
#: Schema versions the loader accepts. Version 2 only adds the optional
#: ``legal_rates`` section; the shipped and remote data stay on version 1.
SUPPORTED_SCHEMA_VERSIONS = frozenset({1, 2})
LEGAL_RATES_MIN_SCHEMA = 2
BUNDLED_PATH = Path(__file__).parent / "data" / "registry.json"

COMPONENT_KINDS = frozenset(
    {
        "purchase_markup",
        "feed_in_markup",
        "feed_in_fee_per_kwh",
        "feed_in_fee_fixed_month",
        "feed_in_bonus",
        "fixed_monthly",
    }
)
KIND_DIRECTION: dict[str, str] = {
    "purchase_markup": "supplier_cost",
    "feed_in_markup": "compensation",
    "feed_in_fee_per_kwh": "cost",
    "feed_in_fee_fixed_month": "fixed_cost",
    "feed_in_bonus": "conditional_bonus",
    "fixed_monthly": "fixed_cost",
}
_FEED_IN_SIGN = {"compensation": 1, "conditional_bonus": 1, "cost": -1}
_FEED_IN_KINDS = {k for k, d in KIND_DIRECTION.items() if d in _FEED_IN_SIGN}

LEGAL_RATE_KINDS = frozenset({"energy_tax", "tax_credit", "vat", "netting"})
LEGAL_RATE_STATUSES = frozenset({"confirmed", "announced"})

FEED_IN_PER_KWH_KINDS = frozenset(k for k in KIND_DIRECTION if k in _FEED_IN_KINDS)


def direction_of(kind: str) -> str:
    """The direction of a component kind (see ``KIND_DIRECTION``)."""
    return KIND_DIRECTION[kind]


def feed_in_sign(kind: str) -> int:
    """+1 when a per-kWh feed-in kind adds to feed-in, -1 when it subtracts, else 0."""
    return _FEED_IN_SIGN.get(KIND_DIRECTION[kind], 0)


CONTRACT_TYPES = frozenset({"dynamic", "fixed"})
COMPONENT_STATUSES = frozenset({"confirmed", "missing", "assumed"})
STATUTORY_STATUSES = frozenset({"confirmed", "announced"})
RESOLUTIONS = frozenset({"hour", "quarter"})
DOUBLE_TAX_VALUES = frozenset({"yes", "no", "unknown"})


@dataclass(frozen=True, slots=True)
class Source:
    url: str
    retrieved_at: date
    doc_date: date | None


@dataclass(frozen=True, slots=True)
class Component:
    kind: str
    value: float | None  # None only for status "missing"; never read as 0
    unit: str
    incl_vat: bool
    condition: str | None
    confirmed: bool
    note: str | None
    status: str = "assumed"
    source_url: str | None = None
    source_date: date | None = None


@dataclass(frozen=True, slots=True)
class Profile:
    supplier_id: str
    contract_id: str
    valid_from: date
    valid_to: date | None
    version: int
    source: Source
    resolution: str
    battery_double_tax: str
    components: tuple[Component, ...]
    contract_type: str = "dynamic"
    price_source: str | None = None


@dataclass(frozen=True, slots=True)
class LegalRate:
    """One statutory rate with its validity window and source.

    ``valid_to`` is exclusive, like ``Profile.valid_to``; None is open-ended.
    A confirmed rate always carries ``source_url`` and ``retrieved_at``.
    """

    kind: str
    value: float
    valid_from: date
    valid_to: date | None
    source_url: str | None
    retrieved_at: date | None
    status: str


@dataclass(frozen=True, slots=True)
class StatutoryYear:
    """Dated statutory energy tax and tax reduction for one year."""

    year: int
    valid_from: date
    energy_tax_eur_kwh: float  # EUR/kWh excl. VAT
    tax_reduction_eur_year: float  # EUR per connection and year
    status: str  # "confirmed" | "announced"
    source_url: str | None
    source_date: date | None
    note: str | None = None
    source_quote: str | None = None  # quoted primary-source text with the rate


@dataclass(frozen=True, slots=True)
class Registry:
    schema_version: int
    data_version: int
    generated_at: datetime
    profiles: tuple[Profile, ...]
    legal_rates: tuple[LegalRate, ...] = ()
    statutory_rules: tuple[StatutoryYear, ...] = ()


def _mapping(raw: Any, field: str) -> Mapping[str, Any]:
    if not isinstance(raw, Mapping):
        raise ValueError(f"{field} must be an object, got {raw!r}")
    return raw


def _int(raw: Any, field: str) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(f"{field} must be an integer, got {raw!r}")
    return raw


def _bool(raw: Any, field: str) -> bool:
    if not isinstance(raw, bool):
        raise ValueError(f"{field} must be true or false, got {raw!r}")
    return raw


def _str(raw: Any, field: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"{field} must be a non-empty string, got {raw!r}")
    return raw


def _opt_str(raw: Any, field: str) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError(f"{field} must be a string or null, got {raw!r}")
    return raw


def _number(raw: Any, field: str) -> float:
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        raise ValueError(f"{field} must be a number, got {raw!r}")
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError(f"{field} must be finite, got {raw!r}")
    return value


def _date(raw: Any, field: str) -> date:
    if not isinstance(raw, str):
        raise ValueError(f"{field} must be an ISO date, got {raw!r}")
    try:
        return date.fromisoformat(raw)
    except ValueError as err:
        raise ValueError(f"{field} must be an ISO date, got {raw!r}") from err


def _choice(raw: Any, field: str, allowed: frozenset[str]) -> str:
    if not isinstance(raw, str) or raw not in allowed:
        raise ValueError(f"{field} must be one of {sorted(allowed)}, got {raw!r}")
    return raw


def _source(raw: Any, field: str) -> Source:
    data = _mapping(raw, field)
    url = _str(data.get("url"), f"{field}.url")
    if not url.startswith("https://") or len(url) <= len("https://"):
        raise ValueError(f"{field}.url must be an https URL, got {url!r}")
    doc_raw = data.get("doc_date")
    return Source(
        url=url,
        retrieved_at=_date(data.get("retrieved_at"), f"{field}.retrieved_at"),
        doc_date=None if doc_raw is None else _date(doc_raw, f"{field}.doc_date"),
    )


def _component(raw: Any, field: str) -> Component:
    data = _mapping(raw, field)
    confirmed = _bool(data.get("confirmed"), f"{field}.confirmed")
    status_raw = data.get("status")
    status = (
        ("confirmed" if confirmed else "assumed")
        if status_raw is None
        else _choice(status_raw, f"{field}.status", COMPONENT_STATUSES)
    )
    if status_raw is not None and (status == "confirmed") != confirmed:
        raise ValueError(
            f"{field}.status {status!r} contradicts confirmed={confirmed!r}"
        )
    url_raw = data.get("source_url")
    source_url = None
    if url_raw is not None:
        source_url = _str(url_raw, f"{field}.source_url")
        if not source_url.startswith("https://") or len(source_url) <= 8:
            raise ValueError(
                f"{field}.source_url must be an https URL, got {source_url!r}"
            )
    date_raw = data.get("source_date")
    source_date = None if date_raw is None else _date(date_raw, f"{field}.source_date")
    if confirmed or status == "confirmed":
        if source_url is None:
            raise ValueError(f"{field}.source_url is required for a confirmed status")
        if source_date is None:
            raise ValueError(f"{field}.source_date is required for a confirmed status")
    value_raw = data.get("value")
    value = (
        None
        if status == "missing" and value_raw is None
        else _number(value_raw, f"{field}.value")
    )
    if value is not None and value < 0:
        raise ValueError(
            f"{field}.value must not be negative, got {value!r}"
            " (the kind carries the sign)"
        )
    return Component(
        kind=_choice(data.get("kind"), f"{field}.kind", COMPONENT_KINDS),
        value=value,
        unit=_str(data.get("unit"), f"{field}.unit"),
        incl_vat=_bool(data.get("incl_vat"), f"{field}.incl_vat"),
        condition=_opt_str(data.get("condition"), f"{field}.condition"),
        confirmed=confirmed,
        note=_opt_str(data.get("note"), f"{field}.note"),
        status=status,
        source_url=source_url,
        source_date=source_date,
    )


def _profile(raw: Any, field: str) -> Profile:
    data = _mapping(raw, field)
    valid_from = _date(data.get("valid_from"), f"{field}.valid_from")
    valid_to_raw = data.get("valid_to")
    valid_to = (
        None if valid_to_raw is None else _date(valid_to_raw, f"{field}.valid_to")
    )
    if valid_to is not None and valid_to <= valid_from:
        raise ValueError(
            f"{field}.valid_to must be after valid_from, got {valid_to_raw!r}"
        )
    comps_raw = data.get("components")
    if not isinstance(comps_raw, Sequence) or isinstance(comps_raw, str | bytes):
        raise ValueError(f"{field}.components must be a list, got {comps_raw!r}")
    contract_type_raw = data.get("contract_type")
    components = tuple(
        _component(c, f"{field}.components[{i}]") for i, c in enumerate(comps_raw)
    )
    # The unit is part of the key: a feed_in_markup in eur_per_kwh and one as a
    # fraction_of_supply_tariff floor are two different components.
    seen: dict[tuple[str, str | None, str], int] = {}
    for i, comp in enumerate(components):
        key = (comp.kind, comp.condition, comp.unit)
        if key in seen:
            raise ValueError(
                f"{field}.components[{i}] repeats kind {comp.kind!r} with condition"
                f" {comp.condition!r} of components[{seen[key]}]"
            )
        seen[key] = i
    return Profile(
        contract_type=(
            "dynamic"
            if contract_type_raw is None
            else _choice(contract_type_raw, f"{field}.contract_type", CONTRACT_TYPES)
        ),
        price_source=_opt_str(data.get("price_source"), f"{field}.price_source"),
        supplier_id=_str(data.get("supplier_id"), f"{field}.supplier_id"),
        contract_id=_str(data.get("contract_id"), f"{field}.contract_id"),
        valid_from=valid_from,
        valid_to=valid_to,
        version=_int(data.get("version"), f"{field}.version"),
        source=_source(data.get("source"), f"{field}.source"),
        resolution=_choice(data.get("resolution"), f"{field}.resolution", RESOLUTIONS),
        battery_double_tax=_choice(
            data.get("battery_double_tax"),
            f"{field}.battery_double_tax",
            DOUBLE_TAX_VALUES,
        ),
        components=components,
    )


def _legal_rate(raw: Any, field: str) -> LegalRate:
    data = _mapping(raw, field)
    status = _choice(data.get("status"), f"{field}.status", LEGAL_RATE_STATUSES)
    url_raw = data.get("source_url")
    url = None if url_raw is None else _str(url_raw, f"{field}.source_url")
    if url is not None and (
        not url.startswith("https://") or len(url) <= len("https://")
    ):
        raise ValueError(f"{field}.source_url must be an https URL, got {url!r}")
    retrieved_raw = data.get("retrieved_at")
    retrieved = (
        None if retrieved_raw is None else _date(retrieved_raw, f"{field}.retrieved_at")
    )
    if status == "confirmed" and (url is None or retrieved is None):
        raise ValueError(f"{field} is confirmed and needs source_url and retrieved_at")
    valid_from = _date(data.get("valid_from"), f"{field}.valid_from")
    valid_to_raw = data.get("valid_to")
    valid_to = (
        None if valid_to_raw is None else _date(valid_to_raw, f"{field}.valid_to")
    )
    if valid_to is not None and valid_to <= valid_from:
        raise ValueError(f"{field}.valid_to must be after valid_from")
    value = _number(data.get("value"), f"{field}.value")
    if value < 0:
        raise ValueError(f"{field}.value must not be negative, got {value!r}")
    return LegalRate(
        kind=_choice(data.get("kind"), f"{field}.kind", LEGAL_RATE_KINDS),
        value=value,
        valid_from=valid_from,
        valid_to=valid_to,
        source_url=url,
        retrieved_at=retrieved,
        status=status,
    )


def _check_legal_rate_overlaps(rates: Sequence[LegalRate]) -> None:
    by_kind: dict[str, list[LegalRate]] = {}
    for rate in rates:
        by_kind.setdefault(rate.kind, []).append(rate)
    for kind, group in by_kind.items():
        ordered = sorted(group, key=lambda r: r.valid_from)
        for prev, cur in pairwise(ordered):
            if prev.valid_to is None or prev.valid_to > cur.valid_from:
                raise ValueError(
                    f"legal_rates validity windows overlap for {kind} "
                    f"at {cur.valid_from.isoformat()}"
                )


# Confirming a statutory year from this year on needs a quoted primary source.
# Earlier confirmed years (the bundled 2026 rule) predate the quote check.
# Primary sources to check for 2027: the Staatsblad publication of the
# Belastingplan 2027 and the corrected Belastingdienst fiscal key table.
_QUOTE_REQUIRED_FROM_YEAR = 2027


def _quote_contains_value(quote: str, value: float) -> bool:
    """True when ``quote`` holds ``value`` as a whole number token."""
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    for variant in {text, text.replace(".", ",")}:
        if re.search(rf"(?<![\d.,]){re.escape(variant)}(?![\d]|[.,]\d)", quote):
            return True
    return False


def _statutory_year(raw: Any, field: str) -> StatutoryYear:
    data = _mapping(raw, field)
    year = _int(data.get("year"), f"{field}.year")
    status = _choice(data.get("status"), f"{field}.status", STATUTORY_STATUSES)
    url_raw = data.get("source_url")
    source_url = None
    if url_raw is not None:
        source_url = _str(url_raw, f"{field}.source_url")
        if not source_url.startswith("https://") or len(source_url) <= 8:
            raise ValueError(
                f"{field}.source_url must be an https URL, got {source_url!r}"
            )
    date_raw = data.get("source_date")
    source_date = None if date_raw is None else _date(date_raw, f"{field}.source_date")
    if status == "confirmed":
        if source_url is None:
            raise ValueError(f"{field}.source_url is required for a confirmed status")
        if source_date is None:
            raise ValueError(f"{field}.source_date is required for a confirmed status")
    quote_raw = data.get("source_quote")
    source_quote = (
        None if quote_raw is None else _str(quote_raw, f"{field}.source_quote")
    )
    quote_needed = status == "confirmed" and year >= _QUOTE_REQUIRED_FROM_YEAR
    if quote_needed and not (source_quote and source_quote.strip()):
        raise ValueError(f"{field}.source_quote is required for a confirmed status")
    valid_from_raw = data.get("valid_from")
    valid_from = (
        date(year, 1, 1)
        if valid_from_raw is None
        else _date(valid_from_raw, f"{field}.valid_from")
    )
    tax = _number(data.get("energy_tax_eur_kwh"), f"{field}.energy_tax_eur_kwh")
    reduction = _number(
        data.get("tax_reduction_eur_year"), f"{field}.tax_reduction_eur_year"
    )
    for name, value in (
        ("energy_tax_eur_kwh", tax),
        ("tax_reduction_eur_year", reduction),
    ):
        if value < 0:
            raise ValueError(f"{field}.{name} must not be negative, got {value!r}")
    if (
        status == "confirmed"
        and source_quote
        and not _quote_contains_value(source_quote, tax)
    ):
        raise ValueError(
            f"{field}.source_quote must contain the energy tax value {tax!r}"
        )
    return StatutoryYear(
        year=year,
        valid_from=valid_from,
        energy_tax_eur_kwh=tax,
        tax_reduction_eur_year=reduction,
        status=status,
        source_url=source_url,
        source_date=source_date,
        note=_opt_str(data.get("note"), f"{field}.note"),
        source_quote=source_quote,
    )


def _statutory_rules(raw: Any) -> tuple[StatutoryYear, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, Sequence) or isinstance(raw, str | bytes):
        raise ValueError(f"statutory_rules must be a list, got {raw!r}")
    years = tuple(
        _statutory_year(y, f"statutory_rules[{i}]") for i, y in enumerate(raw)
    )
    seen: set[int] = set()
    for y in years:
        if y.year in seen:
            raise ValueError(f"statutory_rules repeats year {y.year}")
        seen.add(y.year)
    return tuple(sorted(years, key=lambda y: y.valid_from))


def _check_overlaps(profiles: Sequence[Profile]) -> None:
    by_contract: dict[tuple[str, str], list[Profile]] = {}
    for profile in profiles:
        key = (profile.supplier_id, profile.contract_id)
        by_contract.setdefault(key, []).append(profile)
    for (supplier, contract), group in by_contract.items():
        ordered = sorted(group, key=lambda p: p.valid_from)
        for prev, cur in pairwise(ordered):
            if prev.valid_to is None or prev.valid_to > cur.valid_from:
                raise ValueError(
                    f"profiles validity windows overlap for {supplier}/{contract} "
                    f"at {cur.valid_from.isoformat()}"
                )


def load_registry(document: Any) -> Registry:
    """Validate a parsed JSON document and return a frozen ``Registry``."""
    data = _mapping(document, "registry")
    schema_version = _int(data.get("schema_version"), "schema_version")
    if schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        raise ValueError(
            f"schema_version {schema_version!r} is not supported "
            f"(expected one of {sorted(SUPPORTED_SCHEMA_VERSIONS)})"
        )
    generated_raw = _str(data.get("generated_at"), "generated_at")
    try:
        generated_at = datetime.fromisoformat(generated_raw)
    except ValueError as err:
        raise ValueError(
            f"generated_at must be an ISO datetime, got {generated_raw!r}"
        ) from err
    profiles_raw = data.get("profiles")
    if not isinstance(profiles_raw, Sequence) or isinstance(profiles_raw, str | bytes):
        raise ValueError(f"profiles must be a list, got {profiles_raw!r}")
    profiles = tuple(_profile(p, f"profiles[{i}]") for i, p in enumerate(profiles_raw))
    _check_overlaps(profiles)
    legal_rates: tuple[LegalRate, ...] = ()
    if "legal_rates" in data:
        if schema_version < LEGAL_RATES_MIN_SCHEMA:
            raise ValueError(
                f"legal_rates needs schema_version >= {LEGAL_RATES_MIN_SCHEMA}"
            )
        rates_raw = data["legal_rates"]
        if not isinstance(rates_raw, Sequence) or isinstance(rates_raw, str | bytes):
            raise ValueError(f"legal_rates must be a list, got {rates_raw!r}")
        legal_rates = tuple(
            _legal_rate(r, f"legal_rates[{i}]") for i, r in enumerate(rates_raw)
        )
        _check_legal_rate_overlaps(legal_rates)
    statutory = _statutory_rules(data.get("statutory_rules"))
    return Registry(
        schema_version=schema_version,
        data_version=_int(data.get("data_version"), "data_version"),
        generated_at=generated_at,
        profiles=profiles,
        legal_rates=legal_rates,
        statutory_rules=statutory,
    )


def profile_at(
    registry: Registry, supplier_id: str, contract_id: str, local_date: date
) -> Profile | None:
    """Profile with ``valid_from <= local_date < valid_to``, else ``None``."""
    for profile in registry.profiles:
        if profile.supplier_id != supplier_id or profile.contract_id != contract_id:
            continue
        if profile.valid_from <= local_date and (
            profile.valid_to is None or local_date < profile.valid_to
        ):
            return profile
    return None


def next_profile_after(
    registry: Registry, supplier_id: str, contract_id: str, local_date: date
) -> Profile | None:
    """Profile with the smallest ``valid_from`` after ``local_date``, else ``None``."""
    upcoming = [
        p
        for p in registry.profiles
        if p.supplier_id == supplier_id
        and p.contract_id == contract_id
        and p.valid_from > local_date
    ]
    return min(upcoming, key=lambda p: p.valid_from, default=None)


def load_bundled(path: Path | None = None) -> Registry:
    """Load the registry file shipped inside the package (blocking file read)."""
    target = BUNDLED_PATH if path is None else path
    return load_registry(json.loads(target.read_text(encoding="utf-8")))


@dataclass(frozen=True, slots=True)
class RegistryState:
    """Which registry is in use; ``reason`` is a short code, never file content."""

    source: str  # "override" | "cached" | "bundled" | "none"
    reason: str | None = None


def load_effective(override_path: Path | None) -> tuple[Registry, RegistryState]:
    """Load the override when it passes the strict validation, else the bundled file.

    Blocking file read: call it in the executor. A missing, unreadable, malformed
    or schema-invalid override falls back to the bundled registry with a reason
    code. A failing bundled file propagates to the caller.
    """
    reason: str | None = None
    if override_path is not None:
        try:
            return (
                load_bundled(override_path),
                RegistryState(source="override"),
            )
        except FileNotFoundError:
            reason = "override_missing"
        except OSError:
            reason = "override_unreadable"
        except ValueError:  # includes JSONDecodeError and UnicodeDecodeError
            reason = "override_invalid"
    return load_bundled(), RegistryState(source="bundled", reason=reason)
