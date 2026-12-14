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

from .ems.tariffs.registry import Registry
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
