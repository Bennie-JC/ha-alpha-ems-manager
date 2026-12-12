"""Supplier profile resolution for the runner and its repair issue.

Notification only: it creates and deletes one Home Assistant repair issue and
writes nothing to the device. The issue registry is not a write site of
``tests/test_ems_write_sites.py``, so the safety checklist does not change.
Opt-in: without a selected supplier nothing here does anything.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from ..const import DOMAIN
from ..ems.tariffs.model import TariffRules
from ..ems.tariffs.registry import (
    Profile,
    Registry,
    RegistryState,
    load_effective,
)
from ..ems.tariffs.terms import Resolution, UserTerms, resolve

ISSUE_ID = "supplier_profile_unconfirmed"
_LAST_KEY = f"{DOMAIN}_registry_issue_state"


_LOGGER = logging.getLogger(__name__)

OVERRIDE_DIR = "alpha_ems_manager"
OVERRIDE_FILE = "registry_override.json"

_BUNDLED: Registry | None = None
_STATE = RegistryState(source="none", reason="not_loaded")


def registry_state() -> RegistryState:
    """Which registry the integration uses and why (a reason code, no contents)."""
    return _STATE


async def async_prime_registry(hass: HomeAssistant) -> None:
    """Load the effective registry in the executor; the event loop never reads it.

    An optional local override replaces the bundled file when it passes the strict
    validation. A corrupt bundled file is logged and leaves the cache empty, so
    ``resolve_supplier`` returns ``None`` instead of setup failing.
    """
    global _BUNDLED, _STATE
    if _BUNDLED is not None:
        return
    override = Path(hass.config.path(OVERRIDE_DIR, OVERRIDE_FILE))
    try:
        _BUNDLED, _STATE = await hass.async_add_executor_job(load_effective, override)
    except (ValueError, OSError) as err:
        _STATE = RegistryState(source="none", reason="bundled_unreadable")
        _LOGGER.error("Bundled supplier registry is unreadable: %s", err)
    else:
        if _STATE.reason is not None:
            _LOGGER.warning("Registry override ignored: %s", _STATE.reason)


async def async_load_registry(hass: HomeAssistant) -> Registry:
    """The effective registry for flows, services and diagnostics.

    Raises ``OSError`` when no registry could be loaded at all.
    """
    await async_prime_registry(hass)
    return _registry()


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
        terms = UserTerms.from_dict(getattr(cfg, "user_terms", None) or {})
        return resolve(_registry(), terms, supplier, contract, dt_util.now().date())
    except (ValueError, OSError):
        return None


@dataclass(frozen=True)
class ProfileTerms:
    """Confirmed profile terms, each kept as its own value (EUR, excl. VAT).

    ``feed_in_compensation`` is feed-in markup plus bonus (per kWh);
    ``feed_in_fee_per_kwh`` is a cost, kept positive. ``feed_in_fee_fixed_month_eur``
    is a fixed monthly amount and is never part of a per-kWh price.
    """

    purchase_margin: float = 0.0
    feed_in_compensation: float = 0.0
    feed_in_fee_per_kwh: float = 0.0
    feed_in_fee_fixed_month_eur: float = 0.0


def profile_terms_excl_vat(profile: Profile) -> ProfileTerms:
    """The confirmed components of ``profile`` as separate values.

    The margin is excl. VAT (the price builder adds VAT once). Feed-in
    components carry no VAT in the live path: they are taken as stored, whatever
    ``incl_vat`` says. ``simulator._incl`` (comparison path) does add VAT to a
    feed-in value stored excl. VAT; that difference is known and left as is.
    Bonus gating happens in ``terms.resolve``; only confirmed components count.
    """
    vat = TariffRules(energy_tax=0.0).vat
    margin = compensation = fee = fixed = 0.0
    for comp in profile.components:
        if not comp.confirmed:
            continue
        if comp.kind == "purchase_markup":
            margin += comp.value / (1.0 + vat) if comp.incl_vat else comp.value
        elif comp.kind in ("feed_in_markup", "feed_in_bonus"):
            compensation += comp.value
        elif comp.kind == "feed_in_fee_per_kwh":
            fee += comp.value
        elif comp.kind == "feed_in_fee_fixed_month":
            fixed += comp.value
    return ProfileTerms(margin, compensation, fee, fixed)


def sync_registry_issue(coord: Any) -> None:
    """Make the repair issue match the confirmation state of the profile."""
    hass = getattr(coord, "hass", None)
    entry_id = getattr(getattr(coord, "entry", None), "entry_id", None)
    cfg = getattr(coord, "config", None)
    if hass is None or entry_id is None or cfg is None:
        return
    resolution = resolve_supplier(cfg)
    needs = resolution is not None and resolution.needs_confirmation
    reasons = "; ".join(resolution.reasons) if resolution else ""
    data = getattr(hass, "data", None)
    if not isinstance(data, dict):
        return
    last: dict[str, bool] = data.setdefault(_LAST_KEY, {})
    if last.get(entry_id, False) == needs:
        return
    if needs:
        ir.async_create_issue(
            hass,
            DOMAIN,
            ISSUE_ID,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="supplier_profile",
            translation_placeholders={
                "supplier": f"{cfg.supplier_id} / {cfg.contract_id}",
                "reasons": reasons,
            },
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, ISSUE_ID)
    last[entry_id] = needs
