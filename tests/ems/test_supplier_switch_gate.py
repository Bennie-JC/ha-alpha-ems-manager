"""Tariff gate follows a changed supplier_id across the five registry suppliers.

Expectations are derived from the ACTUAL bundled registry (unconfirmed kinds of
the profile the assessment judges), so a later data update never turns this red.
The bundled registry is read only; the synthetic case edits an in-test copy.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.tariffs import TariffOptions
from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
    assess_tariffs,
    assess_tariffs_by_step,
)
from custom_components.alpha_ems_manager.ems.tariffs.gate import build_tariff_gate
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    Registry,
    load_bundled,
)
from custom_components.alpha_ems_manager.ems.tariffs.terms import (
    ProfileConfirmation,
    UserTerms,
    is_decision_relevant,
    resolve,
    unconfirmed_kinds,
)

AMS = ZoneInfo("Europe/Amsterdam")
SUPPLIERS = ("frank-energie", "zonneplan", "tibber", "anwb-energie", "nextenergy")
# 2026 only: after Tibber's 2026-09-01 start, before every 2027-01-01 profile.
DAY = date(2026, 10, 1)
STARTS = [
    datetime(2026, 10, 1, 6, 0, tzinfo=UTC) + timedelta(minutes=15 * i)
    for i in range(4)
]
OPTIONS = TariffOptions(
    rules_from=date(2026, 1, 1), energy_tax_table=((date(2026, 1, 1), 0.1),)
)
SAFE_WHEN_MISSING = {"block_arbitrage", "truncate_horizon"}


def _gate(registry: Registry, terms: UserTerms, supplier_id: str):
    """Resolve, assess and build the gate the way the runner wires it."""
    res = resolve(registry, terms, supplier_id, "dynamic", DAY)
    assessment = assess_tariffs(
        OPTIONS, res, DAY, supplier_configured=True, starts=STARTS, tz=AMS
    )
    by_step = assess_tariffs_by_step(
        OPTIONS, [res] * len(STARTS), STARTS, AMS, supplier_configured=True
    )
    reasons = tuple(sorted({*assessment.reasons, *by_step.reasons}))
    gate = build_tariff_gate(
        STARTS,
        AMS,
        {},
        reasons,
        by_step.blocked,
        not assessment.confirmed,
        None,
        assessment.confirmed and by_step.confirmed,
    )
    return res, gate


def _judged_profile(res):
    # A profile awaiting confirmation is what the step assessment judges.
    return res.pending or res.profile


def _expected_unconfirmed(res) -> tuple[str, ...]:
    return unconfirmed_kinds(_judged_profile(res), decision_relevant=True)


@pytest.mark.parametrize("supplier_id", SUPPLIERS)
def test_gate_status_follows_the_unconfirmed_kinds_of_the_supplier(supplier_id):
    res, gate = _gate(load_bundled(), UserTerms(), supplier_id)
    assert _judged_profile(res) is not None
    assert _judged_profile(res).supplier_id == supplier_id
    kinds = _expected_unconfirmed(res)
    assert gate is not None
    if kinds:
        assert gate.tariff_status == "missing"
        assert gate.safe_behaviour in SAFE_WHEN_MISSING
        assert gate.safe_behaviour != "none"
    else:
        assert gate.tariff_status == "confirmed"
        assert gate.safe_behaviour == "none"


@pytest.mark.parametrize("supplier_id", SUPPLIERS)
def test_owner_confirmation_of_the_missing_kinds_makes_the_gate_confirmed(supplier_id):
    registry = load_bundled()
    res, _ = _gate(registry, UserTerms(), supplier_id)
    profile = _judged_profile(res)
    terms = UserTerms(
        confirmations=(
            ProfileConfirmation(
                version=profile.version,
                valid_from=profile.valid_from,
                components=frozenset(unconfirmed_kinds(profile)),
            ),
        )
    )
    res2, gate = _gate(registry, terms, supplier_id)
    assert _expected_unconfirmed(res2) == ()
    assert gate.tariff_status == "confirmed"
    assert gate.safe_behaviour == "none"


def test_switching_supplier_id_changes_the_gate_with_it():
    registry = load_bundled()
    outcomes = {s: _gate(registry, UserTerms(), s)[1].tariff_status for s in SUPPLIERS}
    for supplier_id, status in outcomes.items():
        res, _ = _gate(registry, UserTerms(), supplier_id)
        assert status == ("missing" if _expected_unconfirmed(res) else "confirmed")
    # Every pair with a different expectation yields a different gate status.
    expected = {
        s: bool(_expected_unconfirmed(_gate(registry, UserTerms(), s)[0]))
        for s in SUPPLIERS
    }
    for a in SUPPLIERS:
        for b in SUPPLIERS:
            if expected[a] != expected[b]:
                assert outcomes[a] != outcomes[b]


@pytest.mark.parametrize("supplier_id", SUPPLIERS)
def test_synthetic_unconfirmed_component_stays_missing(supplier_id):
    bundled = load_bundled()
    res, _ = _gate(bundled, UserTerms(), supplier_id)
    target = _judged_profile(res)
    # Confirm every component of a copy, then unconfirm exactly one decision
    # relevant component. The bundled registry object is never modified.
    kinds_before = {p: p.components for p in bundled.profiles}
    components = tuple(replace(c, confirmed=True) for c in target.components)
    first = next(
        i
        for i, c in enumerate(components)
        if c.condition is None and is_decision_relevant(c.kind)
    )
    components = (
        *components[:first],
        replace(components[first], confirmed=False),
        *components[first + 1 :],
    )
    synthetic = replace(
        bundled,
        profiles=tuple(
            replace(p, components=components) if p is target else p
            for p in bundled.profiles
        ),
    )
    assert {p: p.components for p in bundled.profiles} == kinds_before
    res2, gate = _gate(synthetic, UserTerms(), supplier_id)
    assert _expected_unconfirmed(res2) == (components[first].kind,)
    assert gate.tariff_status == "missing"
    assert gate.safe_behaviour in SAFE_WHEN_MISSING
