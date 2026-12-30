"""Guard: the 2027 price path carries no ODE/SDE or other silent surcharge.

Price = (market + energy tax + purchase markup) * (1 + VAT). A new component
kind or statutory row must be added on purpose: update the pins below together
with the tariff rules (registry.py kinds, rules.describe) in the same change.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.tariffs.calculator import (
    supplier_quarter_tariffs,
)
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    BUNDLED_PATH,
    COMPONENT_KINDS,
    LEGAL_RATE_KINDS,
    Component,
    Profile,
    Registry,
    Source,
    load_bundled,
)
from custom_components.alpha_ems_manager.ems.tariffs.rules import (
    DUTCH_RULES,
    describe,
    energy_tax_at,
)

AMS = ZoneInfo("Europe/Amsterdam")
PIN_HINT = " (update this pin together with the tariff rules if the change is intended)"
SURCHARGE_WORD = re.compile(r"(?<![a-z0-9])(ode|sde)(?![a-z0-9])", re.IGNORECASE)


def _registry() -> Registry:
    comp = Component(
        kind="purchase_markup",
        value=0.02,
        unit="eur_per_kwh",
        incl_vat=False,
        condition=None,
        confirmed=True,
        note=None,
    )
    profile = Profile(
        supplier_id="fixture",
        contract_id="dyn",
        valid_from=date(2026, 1, 1),
        valid_to=None,
        version=1,
        source=Source(
            url="https://example.invalid", retrieved_at=date(2026, 12, 1), doc_date=None
        ),
        resolution="quarter",
        battery_double_tax="unknown",
        components=(comp,),
    )
    return Registry(
        schema_version=1,
        data_version=1,
        generated_at=datetime(2026, 12, 1, tzinfo=UTC),
        profiles=(profile,),
    )


def test_component_and_legal_rate_kinds_are_pinned():
    assert {
        "purchase_markup",
        "feed_in_markup",
        "feed_in_fee_per_kwh",
        "feed_in_fee_fixed_month",
        "feed_in_bonus",
        "fixed_monthly",
    } == COMPONENT_KINDS, "component kinds changed" + PIN_HINT
    assert {
        "energy_tax",
        "tax_credit",
        "vat",
        "netting",
    } == LEGAL_RATE_KINDS, "legal rate kinds changed" + PIN_HINT


def test_rules_describe_row_names_are_pinned():
    names = {row["name"] for row in describe(DUTCH_RULES)}
    assert names == {
        "energy_tax_eur_kwh",
        "tax_reduction_eur_year",
        "vat",
        "netting_end",
    }, "statutory rule rows changed" + PIN_HINT


def test_2027_supplier_price_is_exact():
    tax, _ = energy_tax_at(date(2027, 3, 1))
    assert tax == pytest.approx(0.08802, abs=1e-12)
    start = datetime(2027, 3, 1, 11, 0, tzinfo=UTC)
    (tariff,) = supplier_quarter_tariffs(
        [0.10],
        [start],
        _registry(),
        "fixture",
        "dyn",
        AMS,
        energy_tax_excl=tax,
        vat=0.21,
    )
    # (0.10 + 0.02 + 0.08802) * 1.21: any extra additive term breaks this.
    assert tariff.import_price == pytest.approx(0.2517042, abs=1e-9), (
        "2027 price changed" + PIN_HINT
    )


def test_bundled_registry_has_no_ode_sde_key():
    registry = load_bundled()
    kinds = {r.kind for r in registry.legal_rates}
    assert kinds <= LEGAL_RATE_KINDS
    assert not any(SURCHARGE_WORD.search(k) for k in kinds)
    raw = json.loads(BUNDLED_PATH.read_text(encoding="utf-8"))
    for rate in raw.get("legal_rates") or []:
        assert not any(SURCHARGE_WORD.search(k) for k in rate), rate


def test_surcharge_matcher_detects_real_samples():
    for sample in ("ode", "sde", "ODE_surcharge", "sde-toeslag", "opslag_ode"):
        assert SURCHARGE_WORD.search(sample), sample
    for sample in ("mode", "code", "energy_tax", "decode", "vat"):
        assert not SURCHARGE_WORD.search(sample), sample
