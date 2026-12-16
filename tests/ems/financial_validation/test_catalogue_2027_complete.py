"""Completeness of the bundled 2027 supplier catalogue.

``PINNED_2027`` in ``test_supplier_sign_matrix`` records the gaps; this module
demands completeness instead: every confirmed component carries its source, every
supplier declares a per-kWh feed-in kind and every required kind is either present
or explicitly marked ``missing``. Unpublished (unconfirmed) components never fail;
they are reported through ``record_property`` (see ``-rA`` and the junit xml).
"""

from __future__ import annotations

import dataclasses

import pytest

from custom_components.alpha_ems_manager.ems.tariffs.registry import Profile

from .test_supplier_sign_matrix import PER_KWH_FEED_IN_KINDS, PROFILES_2027, _id

REQUIRED_KINDS = ("purchase_markup", "fixed_monthly")
# Required kinds a supplier legitimately does not have (no such tariff element).
NOT_APPLICABLE = {("zonneplan", "fixed_monthly")}


def completeness_problems(profile: Profile) -> list[str]:
    """Return every completeness violation of one profile (empty when complete)."""
    problems = []
    for c in profile.components:
        if c.confirmed and (not c.source_url or c.source_date is None):
            problems.append(f"{c.kind}: confirmed without source_url or source_date")
    if not any(c.kind in PER_KWH_FEED_IN_KINDS for c in profile.components):
        problems.append("no per-kWh feed-in kind")
    by_kind = {c.kind: c for c in profile.components}
    for kind in REQUIRED_KINDS:
        if kind in by_kind:
            continue
        if (profile.supplier_id, kind) not in NOT_APPLICABLE:
            problems.append(f"{kind}: absent and not marked missing")
    return problems


def unconfirmed_components(profile: Profile) -> list[str]:
    return [f"{c.kind}={c.status}" for c in profile.components if not c.confirmed]


def test_there_are_2027_profiles():
    assert PROFILES_2027


@pytest.mark.parametrize("profile", PROFILES_2027, ids=_id)
def test_2027_profile_is_complete(profile, record_property):
    unconfirmed = unconfirmed_components(profile)
    # Reported, never failed: unpublished components stay visible in the output.
    record_property("unconfirmed_components", ", ".join(unconfirmed) or "none")
    print(f"{_id(profile)} unconfirmed: {', '.join(unconfirmed) or 'none'}")
    assert completeness_problems(profile) == []


def _synthetic(profile: Profile, index: int = 0, **changes) -> Profile:
    comps = list(profile.components)
    comps[index] = dataclasses.replace(comps[index], **changes)
    return dataclasses.replace(profile, components=tuple(comps))


@pytest.fixture
def complete_profile() -> Profile:
    return next(p for p in PROFILES_2027 if p.supplier_id == "zonneplan")


@pytest.mark.parametrize(
    "changes",
    [{"source_url": None}, {"source_url": ""}, {"source_date": None}],
)
def test_confirmed_component_without_source_fails(complete_profile, changes):
    assert not completeness_problems(complete_profile)
    broken = _synthetic(complete_profile, 0, confirmed=True, **changes)
    assert any("without source" in p for p in completeness_problems(broken))


def test_unconfirmed_component_without_source_does_not_fail(complete_profile):
    loose = _synthetic(
        complete_profile,
        0,
        confirmed=False,
        status="missing",
        value=None,
        source_url=None,
        source_date=None,
    )
    assert completeness_problems(loose) == []
    assert unconfirmed_components(loose)[0].endswith("=missing")


def test_supplier_without_per_kwh_feed_in_kind_fails(complete_profile):
    kept = tuple(
        c for c in complete_profile.components if c.kind not in PER_KWH_FEED_IN_KINDS
    )
    broken = dataclasses.replace(complete_profile, components=kept)
    assert "no per-kWh feed-in kind" in completeness_problems(broken)


def test_absent_required_kind_fails_unless_marked_missing(complete_profile):
    other = next(p for p in PROFILES_2027 if p.supplier_id == "tibber")
    kept = tuple(c for c in other.components if c.kind != "fixed_monthly")
    broken = dataclasses.replace(other, components=kept)
    assert "fixed_monthly: absent and not marked missing" in completeness_problems(
        broken
    )
    missing = _synthetic(
        other,
        [c.kind for c in other.components].index("fixed_monthly"),
        confirmed=False,
        status="missing",
        value=None,
    )
    assert completeness_problems(missing) == []
