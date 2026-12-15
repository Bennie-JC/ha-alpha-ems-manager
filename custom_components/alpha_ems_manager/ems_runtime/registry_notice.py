"""Supplier profile resolution for the runner and its repair issue.

Notification only: it creates and deletes one Home Assistant repair issue and
writes nothing to the device. The issue registry is not a write site of
``tests/test_ems_write_sites.py``, so the safety checklist does not change.
Opt-in: without a selected supplier nothing here does anything.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from ..const import DOMAIN
from ..ems.tariffs.calculator import FRACTION_UNIT, markup_fraction
from ..ems.tariffs.registry import (
    Profile,
    Registry,
    RegistryState,
    direction_of,
    load_bundled,
    load_effective,
    profile_at,
)
from ..ems.tariffs.registry_source import (
    CACHE_ABSENT,
    CACHE_INVALID_REASONS,
    CACHE_SILENT_REASONS,
    RegistryCache,
    load_cached,
)
from ..ems.tariffs.rules import DUTCH_RULES, RuleSet, rules_from_registry
from ..ems.tariffs.terms import (
    Resolution,
    UserTerms,
    field_status,
    resolve,
    uncertain_terms,
    unconfirmed_kinds,
)
from ..ems.tariffs.timeline import ProfileTimeline

ISSUE_ID = "supplier_profile_unconfirmed"
_LAST_KEY = f"{DOMAIN}_registry_issue_state"
INVALID_ISSUE_ID = "tariff_registry_invalid"
_LAST_INVALID_KEY = f"{DOMAIN}_registry_invalid_issue_state"
_INVALID_OVERRIDE_REASONS = frozenset({"override_unreadable", "override_invalid"})
_INVALID_REASONS = _INVALID_OVERRIDE_REASONS | CACHE_INVALID_REASONS


_LOGGER = logging.getLogger(__name__)

OVERRIDE_DIR = "alpha_ems_manager"
OVERRIDE_FILE = "registry_override.json"

_BUNDLED: Registry | None = None
_STATE = RegistryState(source="none", reason="not_loaded")


def registry_state() -> RegistryState:
    """Which registry the integration uses and why (a reason code, no contents)."""
    return _STATE


#: Entries whose registry cache was read since the last full prime. The runner
#: primes on every refresh; this keeps the cache read to once per entry.
_CACHE_CHECKED: set[str] = set()


async def async_prime_registry(
    hass: HomeAssistant, entry_id: str | None = None
) -> None:
    """Load the effective registry in the executor; the event loop never reads it.

    Preference order: a valid local override, a valid cached update of ``entry_id``
    (only with a higher ``data_version``), the bundled file. An invalid cache is
    logged, raises the invalid-registry notice and changes nothing. No network
    call happens here. A corrupt bundled file is logged and leaves the cache
    empty, so ``resolve_supplier`` returns ``None`` instead of setup failing.
    A hass without a config directory or storage (a bare test double) skips the
    override or the cache and keeps the bundled file; it never raises.
    """
    global _BUNDLED, _STATE
    if _BUNDLED is not None:
        # Already primed: another entry may still hold a higher cached version.
        if entry_id is not None and entry_id not in _CACHE_CHECKED:
            await _adopt_cache(hass, entry_id)
        return
    config_path = getattr(getattr(hass, "config", None), "path", None)
    if callable(config_path):
        override: Path | None = Path(config_path(OVERRIDE_DIR, OVERRIDE_FILE))
    else:  # no config directory (a bare test double): the bundled file only
        override = None
        _log_no_store_once()
    _CACHE_CHECKED.clear()
    try:
        _BUNDLED, _STATE = await hass.async_add_executor_job(load_effective, override)
    except (ValueError, OSError) as err:
        _STATE = RegistryState(source="none", reason="bundled_unreadable")
        _LOGGER.error("Bundled supplier registry is unreadable: %s", err)
    else:
        if _STATE.reason == "override_missing":
            # No override file is the normal case: the bundled registry is used.
            _LOGGER.debug("Registry override ignored: %s", _STATE.reason)
        elif _STATE.reason is not None:
            _LOGGER.warning("Registry override ignored: %s", _STATE.reason)
        if entry_id is not None:
            await _adopt_cache(hass, entry_id)


async def async_reprime_registry(hass: HomeAssistant, entry_id: str) -> None:
    """Apply the cached update of ``entry_id`` now, without a restart.

    Same loading and ``data_version`` rule as the first prime, but it runs even
    when a registry is already in force. The registry is swapped only on success;
    an invalid or not-newer cache leaves the one in force untouched.
    """
    if _BUNDLED is None:
        await async_prime_registry(hass, entry_id)
        return
    await _adopt_cache(hass, entry_id)


def _evaluate_cache(
    record: dict[str, Any], today: date
) -> tuple[Registry, RegistryState] | str:
    """Executor job: re-validate a cache record against the bundled file."""
    if not isinstance(record.get("candidate_raw"), str):
        return CACHE_ABSENT
    return load_cached(record, load_bundled(), today)


_NO_STORE_LOGGED = False


def _log_no_store_once() -> None:
    """Debug note, once per process, that the registry cache read was skipped."""
    global _NO_STORE_LOGGED
    if not _NO_STORE_LOGGED:
        _NO_STORE_LOGGED = True
        _LOGGER.debug("No config directory or storage on hass: bundled registry kept")


async def _adopt_cache(hass: HomeAssistant, entry_id: str) -> None:
    """Use the entry's cached catalogue when it is valid and strictly newer."""
    global _BUNDLED, _STATE
    _CACHE_CHECKED.add(entry_id)
    if _BUNDLED is None or _STATE.source == "override":
        return  # nothing loaded, or a local override outranks any cache
    try:
        cache = RegistryCache(hass, entry_id)
    except AttributeError:
        # A hass without storage (no ``hass.data``, a bare test double) has no
        # per-entry cache: keep the registry in force and do not mark the entry
        # checked, so a later prime with real storage still reads its cache.
        _CACHE_CHECKED.discard(entry_id)
        _log_no_store_once()
        return
    try:
        record = await cache.async_load()
        outcome = await hass.async_add_executor_job(
            _evaluate_cache, record, dt_util.now().date()
        )
    except (ValueError, OSError) as err:
        _LOGGER.warning("Registry cache could not be read: %s", err)
        return
    if isinstance(outcome, str):
        if outcome in CACHE_SILENT_REASONS:
            return
        _LOGGER.warning("Cached registry update ignored: %s", outcome)
        if _STATE.reason not in _INVALID_OVERRIDE_REASONS:
            _STATE = RegistryState(source=_STATE.source, reason=outcome)
        return
    registry, state = outcome
    if registry.data_version > _BUNDLED.data_version:
        _BUNDLED, _STATE = registry, state


async def async_load_registry(hass: HomeAssistant) -> Registry:
    """The effective registry for flows, services and diagnostics.

    Raises ``OSError`` when no registry could be loaded at all.
    """
    await async_prime_registry(hass)
    return _registry()


def effective_rules() -> RuleSet:
    """The statutory rule set: registry ``statutory_rules`` over the constants.

    Never touches the disk. Before the registry is loaded, or when it carries no
    block, this is ``DUTCH_RULES`` itself.
    """
    return rules_from_registry(_BUNDLED, DUTCH_RULES)


def _registry() -> Registry:
    """The cached bundled registry; never touches the disk (event loop safe)."""
    if _BUNDLED is None:
        raise OSError("bundled registry not loaded yet")
    return _BUNDLED


def resolve_supplier(cfg: Any) -> Resolution | None:
    """Resolve the selected supplier profile; ``None`` without a usable one.

    ``None`` covers no supplier, an unreadable registry and malformed user terms:
    the caller then keeps the plain option path.
    """
    supplier = getattr(cfg, "supplier_id", "") or ""
    contract = getattr(cfg, "contract_id", "") or ""
    if not supplier or not contract:
        return None
    try:
        registry = _registry()
        today = dt_util.now().date()
        terms = _load_terms(cfg, registry, today)
        return resolve(registry, terms, supplier, contract, today)
    except (ValueError, OSError):
        return None


def _load_terms(cfg: Any, registry: Registry | None, today: date) -> UserTerms:
    """Stored user terms of ``cfg``; legacy confirmations migrate onto ``today``."""
    return UserTerms.from_dict(
        getattr(cfg, "user_terms", None) or {},
        registry=registry,
        supplier_id=getattr(cfg, "supplier_id", "") or "",
        contract_id=getattr(cfg, "contract_id", "") or "",
        today=today,
    )


def resolve_timeline(cfg: Any, tz: tzinfo) -> ProfileTimeline:
    """Per-quarter profile timeline for the configured supplier.

    An unreadable registry, malformed user terms or no supplier give an empty
    timeline (every quarter resolves to no profile).
    """
    supplier = getattr(cfg, "supplier_id", "") or ""
    contract = getattr(cfg, "contract_id", "") or ""
    if not supplier or not contract:
        return ProfileTimeline.empty(tz)
    try:
        registry = _registry()
        terms = _load_terms(cfg, registry, dt_util.now().date())
        return ProfileTimeline.build(registry, terms, supplier, contract, tz)
    except (ValueError, OSError):
        return ProfileTimeline.empty(tz)


@dataclass(frozen=True)
class ProfileTerms:
    """Confirmed profile terms, each kept as its own value (EUR, excl. VAT).

    ``feed_in_compensation`` is feed-in markup plus bonus (per kWh);
    ``feed_in_fee_per_kwh`` is a cost, kept positive. ``feed_in_fee_fixed_month_eur``
    is a fixed monthly amount and is never part of a per-kWh price.
    """

    purchase_margin: float | None = 0.0
    feed_in_compensation: float | None = 0.0
    feed_in_fee_per_kwh: float = 0.0
    feed_in_fee_fixed_month_eur: float = 0.0
    #: Statutory export floor as a share of the market price (largest confirmed
    #: ``fraction_of_supply_tariff`` markup); never part of the flat amount.
    feed_in_floor_fraction: float = 0.0
    unconfirmed: tuple[str, ...] = ()
    # Kinds of the components skipped because they are unconfirmed. They add
    # nothing to the values above (no amount is invented); this makes the skip
    # visible: a value above that lacks such a kind is unknown, not a 0.
    #: The part of ``unconfirmed`` that does not block trading (fixed monthly
    #: amounts, bonuses); they raise a notice only.
    unconfirmed_non_blocking: tuple[str, ...] = ()
    #: Mandatory kinds that are absent or unconfirmed. The matching value above
    #: is ``None`` (unknown), never 0.0; a caller must not price with such terms.
    missing: tuple[str, ...] = ()

    @property
    def complete(self) -> bool:
        """True when every mandatory kind is present and confirmed."""
        return not self.missing


#: Kinds a profile cannot be priced without: the supplier margin on imports.
#: Other kinds are optional (a supplier may charge no feed-in fee).
MANDATORY_KINDS: tuple[str, ...] = ("purchase_markup",)


def missing_mandatory_kinds(
    profile: Profile, earlier: Sequence[Profile] = ()
) -> tuple[str, ...]:
    """Mandatory kinds that ``profile`` should price but cannot (sorted).

    A kind is missing when ``profile`` lists it unconfirmed or without a value
    (status ``missing``), or when it is absent although an ``earlier`` profile
    of the same supplier and contract carried it (continuity). A kind no profile
    of the contract ever carried is absent by design (a feed-in only supplier):
    it is not missing and prices as before.
    """
    listed = {c.kind: c for c in profile.components}
    ever = {c.kind for p in earlier for c in p.components}
    missing = []
    for kind in MANDATORY_KINDS:
        comp = listed.get(kind)
        if comp is None:
            if kind in ever:
                missing.append(kind)
        elif not comp.confirmed or comp.value is None or comp.status == "missing":
            missing.append(kind)
    return tuple(sorted(missing))


def _earlier_profiles(profile: Profile) -> tuple[Profile, ...]:
    """Profiles of the same supplier and contract that start before ``profile``."""
    try:
        registry = _registry()
    except OSError:
        return ()
    return tuple(
        p
        for p in registry.profiles
        if p.supplier_id == profile.supplier_id
        and p.contract_id == profile.contract_id
        and p.valid_from < profile.valid_from
    )


def profile_terms_excl_vat(profile: Profile) -> ProfileTerms:
    """The confirmed components of ``profile`` as separate values.

    The margin is excl. VAT (the price builder adds VAT once). Feed-in
    components carry no VAT in the live path: they are taken as stored, whatever
    ``incl_vat`` says. ``simulator._incl`` (comparison path) does add VAT to a
    feed-in value stored excl. VAT; that difference is known and left as is.
    Bonus gating happens in ``terms.resolve``; only confirmed components count.
    A mandatory kind that is absent or unconfirmed is listed in ``missing`` and
    its value is ``None``: an unknown price is never 0 (reason
    ``missing_component:<kind>``).
    """
    vat = float(DUTCH_RULES.vat.value or 0.0)
    margin = compensation = fee = fixed = 0.0
    for comp in profile.components:
        if not comp.confirmed:
            continue  # also skips status "missing" (value None)
        if comp.kind == "purchase_markup":
            margin += comp.value / (1.0 + vat) if comp.incl_vat else comp.value
        elif direction_of(comp.kind) in ("compensation", "conditional_bonus"):
            if comp.unit in (FRACTION_UNIT, "fraction"):
                continue  # a share of market, not a flat EUR/kWh amount
            compensation += comp.value
        elif direction_of(comp.kind) == "cost":
            fee += comp.value
        elif comp.kind == "feed_in_fee_fixed_month":
            fixed += comp.value
    missing = missing_mandatory_kinds(profile, _earlier_profiles(profile))
    return ProfileTerms(
        None if "purchase_markup" in missing else margin,
        None if "feed_in_markup" in missing else compensation,
        fee,
        fixed,
        markup_fraction(profile),
        unconfirmed_kinds(profile),
        unconfirmed_non_blocking=unconfirmed_kinds(profile, decision_relevant=False),
        missing=missing,
    )


def missing_component_reason(terms: ProfileTerms) -> str | None:
    """``missing_component:<kind>`` for the first missing kind, else ``None``."""
    return f"missing_component:{terms.missing[0]}" if terms.missing else None


def _state_invalid(state: RegistryState) -> bool:
    """True when the registry in use is not the intended one.

    A missing override file is the normal case (no override wanted), so it is
    valid. A failed override or an unreadable bundled file is not. Before the
    first load nothing is known yet, which is not an error.
    """
    if state.source == "none":
        return state.reason != "not_loaded"
    return state.reason in _INVALID_REASONS


_COST_DIRECTIONS = ("supplier_cost", "cost", "fixed_cost")


def profile_term_groups(
    profile: Profile | None, terms: UserTerms
) -> dict[str, list[dict[str, Any]]] | None:
    """The components of ``profile`` in three labelled groups (``None`` without one).

    ``compensation``: money the supplier pays per exported kWh (positive for the
    customer). ``costs``: what the customer pays (supplier margin, feed-in fee,
    fixed amounts); values stay positive, the group carries the sign meaning.
    ``conditional_bonus``: compensation that applies only when its condition
    holds; each entry names the ``condition``. Every entry has ``kind``,
    ``value`` (``None`` when the catalogue has none), ``unit`` and the
    confirmation ``status`` (confirmed, unconfirmed or missing).
    """
    status_of: dict[str, str] = {}
    if profile is None:
        return None
    for row in (field_status(profile, terms) or {}).get("fields", []):
        status_of[row["kind"]] = row["status"]
    groups: dict[str, list[dict[str, Any]]] = {
        "compensation": [],
        "costs": [],
        "conditional_bonus": [],
    }
    for comp in profile.components:
        direction = direction_of(comp.kind)
        entry: dict[str, Any] = {
            "kind": comp.kind,
            "value": comp.value,
            "unit": comp.unit,
            "status": status_of.get(comp.kind, "unconfirmed"),
        }
        if direction == "compensation":
            groups["compensation"].append(entry)
        elif direction == "conditional_bonus":
            entry["condition"] = comp.condition
            groups["conditional_bonus"].append(entry)
        elif direction in _COST_DIRECTIONS:
            groups["costs"].append(entry)
    return groups


def _fmt_term(entry: dict[str, Any]) -> str:
    value = entry["value"]
    if value is None:
        amount = "unknown"
    elif entry["unit"] in (FRACTION_UNIT, "fraction"):
        amount = f"{value * 100:g}%"
    else:
        amount = f"{value:g} {entry['unit']}"
    text = f"{entry['kind']} {amount}"
    if entry.get("condition"):
        text += f" if {entry['condition']}"
    if entry["status"] != "confirmed":
        text += f" ({entry['status']})"
    return text


def term_group_texts(profile: Profile | None, terms: UserTerms) -> dict[str, str]:
    """Notice placeholders: one line per group, ``-`` when the group is empty."""
    groups = profile_term_groups(profile, terms) or {}
    return {
        key: "; ".join(_fmt_term(e) for e in groups.get(key, [])) or "-"
        for key in ("compensation", "costs", "conditional_bonus")
    }


def _profile_fields(
    supplier: str, contract: str, cfg: Any, today: date
) -> dict[str, Any]:
    """Per-field status of the active profile and of the one valid on 2027-01-01."""
    out: dict[str, Any] = {"current": None, "year_2027": None}
    if not (supplier and contract and _BUNDLED is not None):
        return out
    try:
        terms = _load_terms(cfg, _BUNDLED, today)
    except ValueError:
        return out
    for key, day in (("current", today), ("year_2027", max(today, date(2027, 1, 1)))):
        profile = profile_at(_BUNDLED, supplier, contract, day)
        status = field_status(profile, terms)
        if status is not None:
            status["groups"] = profile_term_groups(profile, terms)
        out[key] = status
    return out


def registry_health(cfg: Any, today: date) -> dict[str, Any]:
    """Diagnostics block: source, valid, expired and a reason code (no contents)."""
    state = _STATE
    profile = None
    resolution = None
    supplier = getattr(cfg, "supplier_id", "") or ""
    contract = getattr(cfg, "contract_id", "") or ""
    if supplier and contract and _BUNDLED is not None:
        try:
            resolution = resolve(
                _BUNDLED,
                _load_terms(cfg, _BUNDLED, today),
                supplier,
                contract,
                today,
            )
            profile = resolution.profile
        except (ValueError, OSError):
            profile = None
    expired = (
        profile is not None
        and profile.valid_to is not None
        and profile.valid_to <= today
    )
    uncertain = list(uncertain_terms(resolution, effective_rules(), today))
    if supplier and contract and profile is None:
        uncertain.append("unconfirmed_supplier_profile")
    return {
        "source": state.source,
        "valid": not _state_invalid(state),
        "expired": bool(expired),
        "reason": state.reason,
        "uncertain": list(uncertain),
        "any_uncertain": bool(uncertain),
        "profile_fields": _profile_fields(supplier, contract, cfg, today),
    }


def _sync_invalid_issue(hass: HomeAssistant, data: dict, entry_id: str) -> None:
    """Raise ``tariff_registry_invalid`` once per state change, delete it when valid."""
    state = registry_state()
    bad = _state_invalid(state)
    code = state.reason or state.source
    wanted = code if bad else None
    last: dict[str, str | None] = data.get(_LAST_INVALID_KEY, {})
    if last.get(entry_id) == wanted:
        return
    last = data.setdefault(_LAST_INVALID_KEY, last)
    if bad:
        ir.async_create_issue(
            hass,
            DOMAIN,
            INVALID_ISSUE_ID,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="tariff_registry_invalid",
            translation_placeholders={"reason": code},
        )
    elif last.get(entry_id) is not None:
        ir.async_delete_issue(hass, DOMAIN, INVALID_ISSUE_ID)
    last[entry_id] = wanted


def sync_registry_issue(coord: Any) -> None:
    """Make the repair issue match the confirmation state of the profile."""
    hass = getattr(coord, "hass", None)
    entry_id = getattr(getattr(coord, "entry", None), "entry_id", None)
    cfg = getattr(coord, "config", None)
    if hass is None or entry_id is None or cfg is None:
        return
    data = getattr(hass, "data", None)
    if not isinstance(data, dict):
        return
    _sync_invalid_issue(hass, data, entry_id)
    resolution = resolve_supplier(cfg)
    needs = resolution is not None and resolution.needs_confirmation
    reasons = "; ".join(resolution.reasons) if resolution else ""
    groups = {"compensation": "-", "costs": "-", "conditional_bonus": "-"}
    if resolution is not None:
        with contextlib.suppress(ValueError):
            groups = term_group_texts(
                resolution.pending or resolution.profile,
                _load_terms(cfg, _BUNDLED, dt_util.now().date()),
            )
    # Without any confirmed version to fall back on the prices stay unknown, so
    # that state gets its own text; one issue id either way.
    key = None
    if needs:
        key = "supplier_profile"
        if resolution is not None and resolution.profile is None:
            key = "supplier_profile_unconfirmed"
    last: dict[str, str | None] = data.setdefault(_LAST_KEY, {})
    if last.get(entry_id) == key:
        return
    if key is not None:
        ir.async_create_issue(
            hass,
            DOMAIN,
            ISSUE_ID,
            is_fixable=True,
            data={"entry_id": entry_id, "reasons": reasons, **groups},
            severity=ir.IssueSeverity.WARNING,
            translation_key=key,
            translation_placeholders={
                "supplier": f"{cfg.supplier_id} / {cfg.contract_id}",
                "reasons": reasons,
                **groups,
            },
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, ISSUE_ID)
    last[entry_id] = key


FUTURE_ISSUE_ID = "tariff_missing_future_period"
_FUTURE_KEY = f"{DOMAIN}_future_period_issue_state"
_QUARTER = timedelta(minutes=15)


def window_starts(now: datetime, steps: int) -> list[datetime]:
    """Quarter starts of the planning window: ``floor_quarter(now) + 15 min * i``."""
    first = now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0)
    return [first + _QUARTER * i for i in range(max(0, int(steps)))]


def sync_future_period_issue(coord: Any, now: datetime, tz: tzinfo, steps: int) -> None:
    """Raise ``tariff_missing_future_period`` for dates without any profile.

    Only dates where the timeline resolves to no profile count; a date that falls
    back to an older confirmed profile stays with ``supplier_profile``, and a date
    covered by a profile that is merely unconfirmed (``Resolution.pending``) is
    not missing: ``supplier_profile_unconfirmed`` covers it. The issue
    names the first and last such local date and the supplier, never an amount.
    Deduped per entry on the ``(first, last)`` pair; cleared when none remain.
    """
    hass = getattr(coord, "hass", None)
    entry_id = getattr(getattr(coord, "entry", None), "entry_id", None)
    cfg = getattr(coord, "config", None)
    if hass is None or entry_id is None or cfg is None:
        return
    data = getattr(hass, "data", None)
    if not isinstance(data, dict):
        return
    pair: tuple[str, str] | None = None
    if getattr(cfg, "supplier_id", "") and getattr(cfg, "contract_id", ""):
        timeline = resolve_timeline(cfg, tz)
        starts = window_starts(now, steps)
        missing = {
            timeline.local_date(start)
            for start, res in zip(starts, timeline.resolutions(starts), strict=True)
            if res.profile is None and res.pending is None
        }
        # An empty timeline (unreadable registry) resolves every date to none:
        # that is the invalid-registry issue's business, not a gap notice.
        if missing and timeline.registry is not None:
            pair = (min(missing).isoformat(), max(missing).isoformat())
    last: dict[str, tuple[str, str] | None] = data.setdefault(_FUTURE_KEY, {})
    if last.get(entry_id) == pair:
        return
    issue_id = f"{FUTURE_ISSUE_ID}_{entry_id}"
    if pair is not None:
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=FUTURE_ISSUE_ID,
            translation_placeholders={
                "from": pair[0],
                "to": pair[1],
                "supplier": f"{cfg.supplier_id} / {cfg.contract_id}",
            },
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, issue_id)
    last[entry_id] = pair


PRICE_SUPPLIER_ISSUE_ID = "price_supplier_unresolved"
_LAST_PRICE_KEY = f"{DOMAIN}_price_supplier_issue_state"


def sync_price_supplier_issue(coord: Any) -> None:
    """Raise ``price_supplier_unresolved`` for an unresolvable configured supplier.

    One issue per state change, keyed per entry. Only the reason
    ``supplier_unresolved`` raises it: no supplier is a deliberate opt-out and
    stays a sensor attribute, and ``supplier_unconfirmed`` is already covered by
    the supplier profile repair (one repair per cause). Created and deleted
    through the issue registry only.
    """
    from ..sensor_provider import REASON_SUPPLIER_UNRESOLVED, price_unavailable_reason

    hass = getattr(coord, "hass", None)
    entry_id = getattr(getattr(coord, "entry", None), "entry_id", None)
    cfg = getattr(coord, "config", None)
    if hass is None or entry_id is None or cfg is None:
        return
    data = getattr(hass, "data", None)
    if not isinstance(data, dict):
        return
    wanted = price_unavailable_reason(coord) == REASON_SUPPLIER_UNRESOLVED
    last: dict[str, bool] = data.setdefault(_LAST_PRICE_KEY, {})
    if last.get(entry_id, False) == wanted:
        return
    if wanted:
        ir.async_create_issue(
            hass,
            DOMAIN,
            f"{PRICE_SUPPLIER_ISSUE_ID}_{entry_id}",
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=PRICE_SUPPLIER_ISSUE_ID,
            translation_placeholders={
                "supplier": f"{cfg.supplier_id} / {getattr(cfg, 'contract_id', '')}"
            },
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, f"{PRICE_SUPPLIER_ISSUE_ID}_{entry_id}")
    last[entry_id] = wanted


def clear_price_supplier_issue(hass: Any, entry_id: str) -> None:
    """Delete the price supplier issue of an entry and forget its state (unload)."""
    ir.async_delete_issue(hass, DOMAIN, f"{PRICE_SUPPLIER_ISSUE_ID}_{entry_id}")
    data = getattr(hass, "data", None)
    if isinstance(data, dict):
        data.get(_LAST_PRICE_KEY, {}).pop(entry_id, None)
