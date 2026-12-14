"""Fix flow of the repair issues ``supplier_profile_unconfirmed`` and
``tariffs_unconfirmed`` (the latter only when the supplier profile is its sole
cause).

One confirm action stores the same confirmation the options step
``supplier_terms`` stores, through ``UserTerms.confirm_profile``. The flow
confirms the components of the profile in effect only and never a condition
(a conditional bonus stays unconfirmed). Nothing is applied to prices here.
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.components.repairs import RepairsFlow
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult
from homeassistant.util import dt as dt_util

from .const import CONF_CONTRACT_ID, CONF_SUPPLIER_ID, CONF_USER_TERMS, DOMAIN
from .ems.tariffs.registry import Profile, direction_of, profile_at
from .ems.tariffs.terms import UserTerms, unconfirmed_kinds
from .ems_runtime.registry_notice import ISSUE_ID, async_load_registry
from .ems_runtime.tariff_notice import ISSUE_ID as TARIFFS_ISSUE_ID

_SIGN = {"compensation": "compensation", "conditional_bonus": "compensation"}


def _component_lines(profile: Profile) -> str:
    """Every component with value, sign (compensation or cost) and VAT basis."""
    lines = []
    for comp in profile.components:
        sign = _SIGN.get(direction_of(comp.kind), direction_of(comp.kind))
        vat = "incl. VAT" if comp.incl_vat else "excl. VAT"
        value = "no value" if comp.value is None else f"{comp.value:g} {comp.unit}"
        extra = f", needs condition {comp.condition}" if comp.condition else ""
        lines.append(f"- {comp.kind}: {value}, {sign}, {vat}{extra}")
    return "\n".join(lines)


# Notice texts the issue ``data`` carries into the flow (the flow gets no issue
# placeholders of its own); every key has a "-" default.
NOTICE_PLACEHOLDER_KEYS = (
    "reasons",
    "compensation",
    "costs",
    "conditional_bonus",
    "missing",
)


def profile_placeholders(profile: Profile) -> dict[str, str]:
    """Description placeholders of the fix flow, taken from the registry profile."""
    doc_date = profile.source.doc_date or profile.source.retrieved_at
    return {
        "supplier": f"{profile.supplier_id} / {profile.contract_id}",
        "version": str(profile.version),
        "components": _component_lines(profile),
        "source_url": profile.source.url,
        "source_date": doc_date.isoformat(),
    }


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None
) -> RepairsFlow:
    """Return the fix flow of ``issue_id``; an unknown id is an error."""
    if issue_id not in (ISSUE_ID, TARIFFS_ISSUE_ID):
        raise ValueError(f"unknown repair issue: {issue_id}")
    return ConfirmSupplierTermsRepairFlow((data or {}).get("entry_id"), data)


class ConfirmSupplierTermsRepairFlow(RepairsFlow):
    """Show the supplier profile and confirm it with one action."""

    def __init__(
        self, entry_id: str | None, data: dict[str, Any] | None = None
    ) -> None:
        self._entry_id = entry_id
        self._notice = {
            key: str(data[key])
            for key in NOTICE_PLACEHOLDER_KEYS
            if data and data.get(key) is not None
        }

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        entry = (
            self.hass.config_entries.async_get_entry(self._entry_id)
            if self._entry_id
            else None
        )
        if entry is None or entry.domain != DOMAIN:
            return self.async_abort(reason="entry_not_found")
        cfg = {**entry.data, **entry.options}
        supplier = cfg.get(CONF_SUPPLIER_ID) or ""
        contract = cfg.get(CONF_CONTRACT_ID) or ""
        today = dt_util.now().date()
        profile = None
        registry = None
        if supplier and contract:
            try:
                registry = await async_load_registry(self.hass)
            except OSError:
                registry = None
            if registry is not None:
                profile = profile_at(registry, supplier, contract, today)
        if profile is None or registry is None:
            return self.async_abort(reason="no_profile")
        if user_input is not None:
            if not user_input.get("confirm_profile"):
                return self.async_abort(reason="not_confirmed")
            try:
                terms = UserTerms.from_dict(
                    cfg.get(CONF_USER_TERMS) or {},
                    registry=registry,
                    supplier_id=supplier,
                    contract_id=contract,
                    today=today,
                )
            except ValueError:
                terms = UserTerms()
            terms = terms.confirm_profile(profile, unconfirmed_kinds(profile), ())
            self.hass.config_entries.async_update_entry(
                entry, options={**entry.options, CONF_USER_TERMS: terms.to_dict()}
            )
            return self.async_create_entry(data={})
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({vol.Required("confirm_profile"): bool}),
            description_placeholders={
                **dict.fromkeys(NOTICE_PLACEHOLDER_KEYS, "-"),
                **self._notice,
                **profile_placeholders(profile),
            },
        )
