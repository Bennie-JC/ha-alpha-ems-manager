"""Narrow supplier catalogue interface for the guided setup wizard.

Workstream E will provide a real supplier catalogue. Until it lands, the default
provider lists the (supplier, contract) pairs of the bundled tariff registry that
``_supplier_terms_schema`` and the economics page already use, so wiring the
catalogue is a one-line ``set_supplier_provider`` swap.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date

from homeassistant.core import HomeAssistant

from .ems.tariffs.registry import Registry, profile_at
from .ems.tariffs.rules import CONFIRMED, DUTCH_RULES, RuleSet, rules_at
from .ems_runtime.registry_notice import async_load_registry


def readable_name(identifier: str) -> str:
    """Return a readable form of an id: ``_``/``-`` become spaces, title-cased."""
    return " ".join(identifier.replace("_", " ").replace("-", " ").split()).title()


@dataclass(frozen=True)
class SupplierChoice:
    """One selectable supplier contract; the ids are the stored option values."""

    supplier_id: str
    contract_id: str

    @property
    def value(self) -> str:
        """Return the single select value for this choice."""
        return f"{self.supplier_id}/{self.contract_id}"

    @property
    def label(self) -> str:
        """Return the readable ``Supplier - Contract`` label (not stored)."""
        supplier = readable_name(self.supplier_id)
        return f"{supplier} - {readable_name(self.contract_id)}"


SupplierProvider = Callable[
    [HomeAssistant, date], Awaitable[tuple[SupplierChoice, ...]]
]


def choices_from_registry(
    registry: Registry, today: date
) -> tuple[SupplierChoice, ...]:
    """Return the distinct pairs that have a profile valid on ``today``."""
    seen: dict[str, SupplierChoice] = {}
    for profile in registry.profiles:
        if profile.valid_from <= today and (
            profile.valid_to is None or today < profile.valid_to
        ):
            choice = SupplierChoice(profile.supplier_id, profile.contract_id)
            seen.setdefault(choice.value, choice)
    return tuple(sorted(seen.values(), key=lambda c: (c.label, c.value)))


async def _registry_provider(
    hass: HomeAssistant, today: date
) -> tuple[SupplierChoice, ...]:
    return choices_from_registry(await async_load_registry(hass), today)


_provider: SupplierProvider = _registry_provider


def set_supplier_provider(provider: SupplierProvider | None) -> None:
    """Install a catalogue provider; ``None`` restores the registry default."""
    global _provider
    _provider = provider or _registry_provider


async def async_supplier_choices(
    hass: HomeAssistant, today: date
) -> tuple[SupplierChoice, ...]:
    """Return the supplier contracts the wizard offers on ``today``."""
    return tuple(await _provider(hass, today))


#: Catalogue component kinds shown as mark-up and feed-in compensation.
TERM_MARKUP = "purchase_markup"
TERM_COMPENSATION = "feed_in_markup"
TERM_VAT = "vat"
TERM_ENERGY_TAX = "energy_tax"


@dataclass(frozen=True)
class CatalogueTerm:
    """One term of a catalogue contract; ``value`` None means not known (never 0)."""

    term: str
    value: float | None
    unit: str
    incl_vat: bool | None
    valid_from: date | None
    valid_to: date | None
    unconfirmed: bool
    source: str | None = None


def terms_for_choice(
    registry: Registry,
    supplier_id: str,
    contract_id: str,
    today: date,
    rules: RuleSet = DUTCH_RULES,
) -> tuple[CatalogueTerm, ...]:
    """Return mark-up, compensation, VAT and energy tax of a contract on ``today``.

    Mark-up and compensation come from the profile valid on ``today`` with its
    validity window; VAT and energy tax come from the statutory rules. An empty
    tuple means no profile is valid. A value that is not confirmed, or not
    known, is flagged ``unconfirmed`` and is never replaced by 0.
    """
    profile = profile_at(registry, supplier_id, contract_id, today)
    if profile is None:
        return ()
    terms: list[CatalogueTerm] = []
    for term in (TERM_MARKUP, TERM_COMPENSATION):
        comp = next((c for c in profile.components if c.kind == term), None)
        terms.append(
            CatalogueTerm(
                term=term,
                value=comp.value if comp else None,
                unit=comp.unit if comp else "eur_per_kwh",
                incl_vat=comp.incl_vat if comp else None,
                valid_from=profile.valid_from,
                valid_to=profile.valid_to,
                unconfirmed=comp is None or comp.value is None or not comp.confirmed,
                source=comp.source_url if comp else None,
            )
        )
    period = rules_at(today, rules)
    later = [y.valid_from for y in rules.years if y.valid_from > period.valid_from]
    tax = period.energy_tax_eur_kwh
    terms.append(
        CatalogueTerm(
            term=TERM_VAT,
            value=rules.vat.value,
            unit="fraction",
            incl_vat=None,
            valid_from=None,
            valid_to=None,
            unconfirmed=rules.vat.value is None or rules.vat.status != CONFIRMED,
            source=rules.vat.source_url,
        )
    )
    terms.append(
        CatalogueTerm(
            term=TERM_ENERGY_TAX,
            value=tax.value,
            unit="eur_per_kwh",
            incl_vat=False,
            valid_from=period.valid_from,
            valid_to=min(later) if later else None,
            unconfirmed=tax.value is None or tax.status != CONFIRMED,
            source=tax.source_url,
        )
    )
    return tuple(terms)
