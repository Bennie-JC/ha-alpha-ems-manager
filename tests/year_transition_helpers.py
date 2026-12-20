"""Shared helpers of the year-transition tests: catalogue suppliers, full profiles.

Synthetic completion only: the bundled catalogue still has unconfirmed and
missing components, so a test that wants a confirmed, priceable profile fills
the gaps with invented values. The bundled registry itself is never edited.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    Component,
    Profile,
    Registry,
    load_bundled,
)

SYNTHETIC_SOURCE = "https://example.invalid/terms"
SYNTHETIC_DATE = date(2026, 6, 1)
# The statutory energy tax of each year, entered as the user's own dated table
# so that the assessment treats the 2027 value as confirmed.
TAX_TABLE = '[["2026-01-01", 0.09161], ["2027-01-01", 0.08802]]'


def catalogue_suppliers() -> list:
    """One pytest param per (supplier, contract) of the bundled catalogue."""
    pairs = sorted({(p.supplier_id, p.contract_id) for p in load_bundled().profiles})
    return [pytest.param(s, c, id=f"{s}/{c}") for s, c in pairs]


def _confirmed(kind: str, value: float, unit: str = "eur_per_kwh") -> Component:
    return Component(
        kind=kind,
        value=value,
        unit=unit,
        incl_vat=False,
        condition=None,
        confirmed=True,
        note=None,
        status="confirmed",
        source_url=SYNTHETIC_SOURCE,
        source_date=SYNTHETIC_DATE,
    )


def _complete_profile(profile: Profile) -> Profile:
    year = profile.valid_from.year
    comps: list[Component] = []
    for c in profile.components:
        if c.kind == "feed_in_bonus" and c.unit != "eur_per_kwh":
            continue  # the calculator refuses a confirmed fraction bonus
        if c.confirmed and c.value is not None:
            comps.append(c)
            continue
        value = c.value
        if value is None:
            value = 7.0 if c.kind == "fixed_monthly" else 0.02 + 0.005 * (year - 2026)
        comps.append(replace(c, value=value, confirmed=True, status="confirmed"))
        comps[-1] = replace(
            comps[-1], source_url=SYNTHETIC_SOURCE, source_date=SYNTHETIC_DATE
        )
    kinds = {c.kind for c in comps}
    if "purchase_markup" not in kinds:
        comps.append(_confirmed("purchase_markup", 0.02 + 0.005 * (year - 2026)))
    if "feed_in_markup" not in kinds:
        comps.append(_confirmed("feed_in_markup", 0.01 + 0.005 * (year - 2026)))
    return replace(profile, components=tuple(comps))


def complete_registry(registry: Registry) -> Registry:
    """A copy whose every profile is confirmed and priceable by the calculator."""
    return replace(
        registry, profiles=tuple(_complete_profile(p) for p in registry.profiles)
    )
