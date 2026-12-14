"""Confirm a new period of unchanged contract terms without asking the user.

``decide`` is pure. ``async_auto_confirm`` applies its answer to the entry: when
the applied catalogue holds a new profile (version / valid_from) for the user's
confirmed supplier and contract and ``classify_update`` says the terms are the
same, the new period gets a ``ProfileConfirmation`` copied from the previous
one. Another supplier or a materially different profile confirms nothing; the
existing unconfirmed-profile notice stays. Running it twice changes nothing.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from ..const import CONF_CONTRACT_ID, CONF_SUPPLIER_ID, CONF_USER_TERMS
from ..ems.tariffs.registry import Profile, Registry, profile_at
from ..ems.tariffs.registry_source import RegistryCache
from ..ems.tariffs.terms import ProfileConfirmation, UserTerms, _confirmed_fallback
from ..ems.tariffs.update_class import classify_update

_LOGGER = logging.getLogger(__name__)


def decide(
    profile_new: Profile | None,
    latest_confirmed_profile: Profile | None,
    terms: UserTerms,
) -> ProfileConfirmation | None:
    """The confirmation to add for ``profile_new``, or ``None`` (ask the user)."""
    if profile_new is None or latest_confirmed_profile is None:
        return None
    if terms.is_confirmed(profile_new):
        return None  # idempotent: this period already has its confirmation
    if latest_confirmed_profile.valid_from >= profile_new.valid_from:
        return None  # only a later period follows a confirmed one
    if not classify_update(latest_confirmed_profile, profile_new).same_terms:
        return None
    previous = terms.confirmation_for(latest_confirmed_profile)
    if previous is None:
        return None
    kinds = {c.kind for c in profile_new.components}
    conditions = {c.condition for c in profile_new.components if c.condition}
    return ProfileConfirmation(
        version=profile_new.version,
        valid_from=profile_new.valid_from,
        components=frozenset(k for k in previous.components if k in kinds),
        conditions=frozenset(c for c in previous.conditions if c in conditions),
    )


def _record(new: Profile, registry: Registry, applied_at: str) -> dict[str, Any]:
    return {
        "applied_at": applied_at,
        "valid_from": new.valid_from.isoformat(),
        "valid_to": new.valid_to.isoformat() if new.valid_to else None,
        "version": new.version,
        "supplier_id": new.supplier_id,
        "contract_id": new.contract_id,
        "catalogue_data_version": registry.data_version,
    }


async def async_auto_confirm(
    hass: HomeAssistant, entry: Any, registry: Registry
) -> bool:
    """Auto-confirm the current period when the terms are unchanged.

    True when a confirmation was added. Fills the sensor mirror from the store.
    """
    from .tariff_applied import set_last_applied

    cache = RegistryCache(hass, entry.entry_id)
    stored = (await cache.async_load()).get("last_applied")
    set_last_applied(hass, entry.entry_id, stored if isinstance(stored, dict) else None)

    supplier = entry.options.get(CONF_SUPPLIER_ID) or ""
    contract = entry.options.get(CONF_CONTRACT_ID) or ""
    if not supplier or not contract:
        return False
    today: date = dt_util.now().date()
    try:
        terms = UserTerms.from_dict(
            entry.options.get(CONF_USER_TERMS) or {},
            registry=registry,
            supplier_id=supplier,
            contract_id=contract,
            today=today,
        )
    except ValueError:
        return False
    new = profile_at(registry, supplier, contract, today)
    confirmation = decide(
        new, _confirmed_fallback(registry, supplier, contract, terms), terms
    )
    if new is None or confirmation is None:
        return False
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            CONF_USER_TERMS: terms.with_confirmation(new, confirmation).to_dict(),
        },
    )
    record = _record(new, registry, dt_util.utcnow().isoformat())
    await cache.async_set_last_applied(record)
    set_last_applied(hass, entry.entry_id, record)
    _LOGGER.info(
        "Supplier terms unchanged: confirmed the new period for %s / %s "
        "(valid from %s, version %s)",
        supplier,
        contract,
        new.valid_from,
        new.version,
    )
    return True
