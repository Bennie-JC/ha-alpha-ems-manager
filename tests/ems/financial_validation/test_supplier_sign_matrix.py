"""Sign and kind matrix over every profile of the bundled supplier registry.

For each profile the per-quarter result of ``supplier_quarter_tariffs`` is
compared with a probe copy in which one component value is raised by a fixed
step, so the direction of every component kind is proven through the
calculator, not only through the kind table (see also
``tests/ems/test_registry_sign_and_type.py`` for the sign class and typing).
The registry itself is never edited: probes are ``dataclasses.replace`` copies.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.tariffs import registry as reg
from custom_components.alpha_ems_manager.ems.tariffs.assessment import assess_tariffs
from custom_components.alpha_ems_manager.ems.tariffs.calculator import (
    FRACTION_UNIT,
    QuarterTariff,
    supplier_quarter_tariffs,
)
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    Component,
    Profile,
    Registry,
    load_bundled,
)
from custom_components.alpha_ems_manager.ems.tariffs.terms import Resolution

# ``KIND_DIRECTION`` does not exist in releases before the sign table, so the
# module still imports there and the pinned case fails on its assertion.
KIND_DIRECTION = getattr(reg, "KIND_DIRECTION", None)

AMS = ZoneInfo("Europe/Amsterdam")
BUNDLED = load_bundled()
PROFILES = BUNDLED.profiles
# Synthetic, fixed inputs. A non-positive market price keeps a statutory
# fraction floor (``floor_feed_in``) out of the direction checks; the floor
# has its own positive-market case.
MARKET_DIRECTION = -0.05
MARKET_FLOOR = 0.10
ENERGY_TAX_EXCL = 0.10
VAT = 0.21
STEP = 0.01
FRACTION_STEP = 1.0
EPS = 1e-12


def _id(profile: Profile) -> str:
    return f"{profile.supplier_id}/{profile.contract_id}/{profile.valid_from}"


def _probe_date(profile: Profile) -> datetime:
    """Local noon of the first day of the profile window, as an aware UTC instant."""
    local = datetime(
        profile.valid_from.year,
        profile.valid_from.month,
        profile.valid_from.day,
        12,
        tzinfo=AMS,
    )
    return local.astimezone(UTC)


def _price(profile: Profile, market: float) -> QuarterTariff:
    registry = Registry(
        schema_version=BUNDLED.schema_version,
        data_version=BUNDLED.data_version,
        generated_at=BUNDLED.generated_at,
        profiles=(profile,),
    )
    (result,) = supplier_quarter_tariffs(
        [market],
        [_probe_date(profile)],
        registry,
        profile.supplier_id,
        profile.contract_id,
        AMS,
        energy_tax_excl=ENERGY_TAX_EXCL,
        vat=VAT,
    )
    assert result is not None, f"{_id(profile)}: no tariff inside its own window"
    return result


def _core(result: QuarterTariff) -> QuarterTariff:
    """The amounts only: unconfirmed_kinds legitimately names skipped components."""
    return dataclasses.replace(result, unconfirmed_kinds=())


def _isolated(profile: Profile, index: int) -> Profile:
    """Unconfirm the other fraction bonuses, which the calculator refuses."""
    comps = tuple(
        c
        if i == index or not (c.kind == "feed_in_bonus" and c.unit != "eur_per_kwh")
        else dataclasses.replace(c, confirmed=False, status="assumed")
        for i, c in enumerate(profile.components)
    )
    return dataclasses.replace(profile, components=comps)


def _with_component(profile: Profile, index: int, **changes) -> Profile:
    comps = list(profile.components)
    comps[index] = dataclasses.replace(comps[index], **changes)
    return dataclasses.replace(profile, components=tuple(comps))


def _without_component(profile: Profile, index: int) -> Profile:
    comps = tuple(c for i, c in enumerate(profile.components) if i != index)
    return dataclasses.replace(profile, components=comps)


def _as_confirmed(comp: Component) -> dict:
    """Changes that make a component count, as a per-kWh EUR value."""
    changes: dict = {"confirmed": True, "status": "confirmed"}
    if comp.kind in {"feed_in_bonus", "feed_in_markup"}:
        changes["unit"] = "eur_per_kwh"  # the calculator refuses other units
    return changes


COMPONENT_CASES = [
    pytest.param(p, i, id=f"{_id(p)}/{c.kind}#{i}")
    for p in PROFILES
    for i, c in enumerate(p.components)
]


def test_profile_cases_cover_the_whole_registry():
    cases = list(PROFILES)
    assert len(cases) == len(load_bundled().profiles) > 0
    assert len({_id(p) for p in cases}) == len(cases)


def _refused_by_calculator(profile: Profile) -> bool:
    """A confirmed bonus in a unit the calculator refuses (calculator.py:73)."""
    return any(
        c.kind == "feed_in_bonus" and c.confirmed and c.unit != "eur_per_kwh"
        for c in profile.components
    )


@pytest.mark.parametrize("profile", PROFILES, ids=_id)
def test_every_profile_prices_without_error(profile):
    """Baseline: each profile is priced for a date inside its window.

    A confirmed fraction ``feed_in_bonus`` (Zonneplan's Zonnebonus) is refused
    by design: the calculator only prices ``eur_per_kwh`` components and the
    fraction bonus is priced in the comparison simulator. Those profiles must
    raise ``ValueError``. Pinned by
    ``tests/ems/test_tariffs_calculator.py::test_confirmed_fraction_bonus_is_refused``;
    if the calculator ever prices the bonus, convert both tests deliberately.
    """
    if _refused_by_calculator(profile):
        with pytest.raises(ValueError, match="unsupported unit 'fraction'"):
            _price(profile, MARKET_DIRECTION)
        return
    result = _price(profile, MARKET_DIRECTION)
    assert result.import_price == result.import_price
    assert result.net_feed_in == result.net_feed_in


@pytest.mark.parametrize("profile", PROFILES, ids=_id)
def test_missing_components_are_never_priced_as_zero(profile):
    missing = [i for i, c in enumerate(profile.components) if c.status == "missing"]
    if not missing:
        pytest.skip("no missing component in this profile")
    for i in missing:
        assert profile.components[i].value is None
    profile = _isolated(profile, missing[0])
    stripped = profile
    for i in sorted(missing, reverse=True):
        stripped = _without_component(stripped, i)
    for market in (MARKET_DIRECTION, MARKET_FLOOR):
        assert _core(_price(profile, market)) == _core(_price(stripped, market))


def test_missing_components_are_counted():
    skipped = _SKIPPED_MISSING
    expected = sum(1 for p in PROFILES for c in p.components if c.status == "missing")
    assert expected > 0
    assert len(skipped) == expected


_SKIPPED_MISSING: list[str] = []
# Filled at collection: one entry per missing component, each skipped below.
for _p in PROFILES:
    for _i, _c in enumerate(_p.components):
        if _c.status == "missing":
            _SKIPPED_MISSING.append(f"{_id(_p)}/{_c.kind}#{_i}")


@pytest.mark.parametrize(("profile", "index"), COMPONENT_CASES)
def test_component_direction(profile, index):
    comp = profile.components[index]
    if comp.value is None:
        pytest.skip(f"{_id(profile)}/{comp.kind}: status missing, value is None")
    direction = reg.direction_of(comp.kind)
    profile = _isolated(profile, index)
    is_fraction_floor = comp.kind == "feed_in_markup" and comp.unit == FRACTION_UNIT
    if is_fraction_floor:
        market, step = MARKET_FLOOR, FRACTION_STEP
        changes = {"confirmed": True, "status": "confirmed"}
    else:
        market, step = MARKET_DIRECTION, STEP
        changes = _as_confirmed(comp)
    base_profile = _with_component(profile, index, **changes)
    up_profile = _with_component(profile, index, **changes, value=comp.value + step)
    before, after = _price(base_profile, market), _price(up_profile, market)
    d_import = after.import_price - before.import_price
    d_feed = after.net_feed_in - before.net_feed_in
    d_fixed = after.fixed_monthly_eur - before.fixed_monthly_eur
    d_feed_fixed = after.feed_in_fixed_month_eur - before.feed_in_fixed_month_eur

    if direction in ("compensation", "conditional_bonus"):
        assert d_feed > EPS, f"{_id(profile)}/{comp.kind}: must raise net_feed_in"
        assert abs(d_import) < EPS
    elif direction == "cost":
        assert d_feed < -EPS, f"{_id(profile)}/{comp.kind}: must lower net_feed_in"
        assert abs(d_import) < EPS
    elif direction == "supplier_cost":
        assert d_import > EPS, f"{_id(profile)}/{comp.kind}: must raise import_price"
        assert abs(d_feed) < EPS
    elif direction == "fixed_cost":
        assert abs(d_import) < EPS
        assert abs(d_feed) < EPS
        assert d_fixed > EPS or d_feed_fixed > EPS
    else:  # pragma: no cover - guarded by the kind tests below
        pytest.fail(f"{comp.kind}: unknown direction {direction!r}")


@pytest.mark.parametrize(("profile", "index"), COMPONENT_CASES)
def test_unconfirmed_component_never_changes_a_price(profile, index):
    comp = profile.components[index]
    if comp.value is None:
        pytest.skip(f"{_id(profile)}/{comp.kind}: status missing, value is None")
    if comp.confirmed:
        pytest.skip("component is confirmed; unconfirmed case needs a copy below")
    # A confirmed fraction bonus elsewhere in the profile (Zonneplan 2027, #3188)
    # is refused by the calculator and is unrelated to the component under test.
    profile = _isolated(profile, index)
    base = _with_component(profile, index, confirmed=False, status="assumed")
    raised = _with_component(
        profile, index, confirmed=False, status="assumed", value=comp.value + STEP
    )
    for market in (MARKET_DIRECTION, MARKET_FLOOR):
        assert _core(_price(base, market)) == _core(_price(raised, market))


@pytest.mark.parametrize(("profile", "index"), COMPONENT_CASES)
def test_conditional_bonus_counts_only_when_confirmed(profile, index):
    comp = profile.components[index]
    if comp.kind != "feed_in_bonus":
        pytest.skip("not a conditional bonus")
    profile = _isolated(profile, index)
    unit = {"unit": "eur_per_kwh"}
    off = _with_component(profile, index, confirmed=False, status="assumed", **unit)
    on = _with_component(profile, index, confirmed=True, status="confirmed", **unit)
    without = _without_component(profile, index)
    assert _core(_price(off, MARKET_DIRECTION)) == _core(
        _price(without, MARKET_DIRECTION)
    )
    assert (
        _price(on, MARKET_DIRECTION).net_feed_in
        > _price(off, MARKET_DIRECTION).net_feed_in
    )


def test_every_registry_kind_has_a_direction():
    assert KIND_DIRECTION is not None
    kinds = {c.kind for p in PROFILES for c in p.components}
    for kind in sorted(kinds):
        assert kind in KIND_DIRECTION, f"registry kind {kind!r} has no direction"
        assert reg.direction_of(kind)


def test_direction_of_an_invented_kind_raises():
    with pytest.raises(KeyError):
        reg.direction_of("invented_kind_without_direction")


def test_frank_2026_feed_in_compensation_raises_net_feed_in():
    """Pinned red case of beta.62: Frank's feed-in compensation was a cost.

    The 2026 Frank profile carries a per-kWh feed-in amount that is
    compensation. Counted (confirmed), a higher amount must raise the net
    feed-in price. Before the sign table it was typed as a fee and lowered it.
    """
    profile = next(
        p
        for p in PROFILES
        if p.supplier_id == "frank-energie" and p.valid_from.year == 2026
    )
    index = next(
        i
        for i, c in enumerate(profile.components)
        if c.kind in {"feed_in_markup", "feed_in_fee_per_kwh"}
    )
    comp = profile.components[index]
    base = _with_component(profile, index, confirmed=True, status="confirmed")
    up = _with_component(
        profile, index, confirmed=True, status="confirmed", value=comp.value + STEP
    )
    assert (
        _price(up, MARKET_DIRECTION).net_feed_in
        > _price(base, MARKET_DIRECTION).net_feed_in
    )


# --- 2027 profiles: pinned kinds, statuses and reasons ----------------------

PER_KWH_FEED_IN_KINDS = {"feed_in_markup", "feed_in_fee_per_kwh"}
# Kinds that only give a notice when unconfirmed (terms.NON_BLOCKING_KINDS).
NOTICE_ONLY_KINDS = {"fixed_monthly", "feed_in_bonus"}
PROFILES_2027 = [p for p in PROFILES if p.valid_from.isoformat() == "2027-01-01"]
# supplier -> {kind: status}; pinned so a dropped or changed component shows up.
PINNED_2027 = {
    "frank-energie": {
        "feed_in_markup": "confirmed",
        "purchase_markup": "confirmed",
        # confirmed by #3397 (Frank comparison page, April 2026 table)
        "fixed_monthly": "confirmed",
        # unconfirmed, added by #4698 (catalogue check 2026-12-28)
        "feed_in_bonus": "assumed",
    },
    "zonneplan": {
        "feed_in_markup": "confirmed",
        "feed_in_bonus": "confirmed",
        "purchase_markup": "confirmed",
        # #3188: the 2027 fixed monthly fee stays unconfirmed (assumed).
        "fixed_monthly": "assumed",
        # #3835: the supplier states it charges no feed-in costs, "altijd".
        "feed_in_fee_per_kwh": "confirmed",
    },
    "tibber": {
        "purchase_markup": "assumed",
        "fixed_monthly": "assumed",
        "feed_in_fee_per_kwh": "assumed",
    },
    "anwb-energie": {
        "purchase_markup": "assumed",
        "feed_in_fee_per_kwh": "confirmed",
        "fixed_monthly": "missing",
    },
    "nextenergy": {
        "feed_in_fee_per_kwh": "confirmed",
        "feed_in_markup": "confirmed",
        "purchase_markup": "missing",
        "fixed_monthly": "missing",
        "feed_in_bonus": "assumed",  # unconfirmed Zonnebonus cap (#4019)
    },
}
COMPONENT_CASES_2027 = [
    pytest.param(p, i, id=f"{_id(p)}/{c.kind}#{i}")
    for p in PROFILES_2027
    for i, c in enumerate(p.components)
    if not c.confirmed
]


def test_2027_profiles_are_the_pinned_suppliers():
    assert {p.supplier_id for p in PROFILES_2027} == set(PINNED_2027)
    assert len(PROFILES_2027) == len(PINNED_2027)


@pytest.mark.parametrize("profile", PROFILES_2027, ids=_id)
def test_2027_profile_pins_kinds_and_statuses(profile):
    # A feed_in_markup may appear twice: a per-kWh amount and a fraction floor.
    keyed = [(c.kind, c.unit) for c in profile.components]
    assert len(set(keyed)) == len(keyed), "duplicate kind and unit"
    actual = {c.kind: c.status for c in profile.components}
    assert actual == PINNED_2027[profile.supplier_id]


@pytest.mark.parametrize("profile", PROFILES_2027, ids=_id)
def test_2027_profile_declares_a_per_kwh_feed_in_kind(profile):
    feed_in = [c for c in profile.components if c.kind in PER_KWH_FEED_IN_KINDS]
    assert feed_in, f"{_id(profile)}: no per-kWh feed-in kind"
    for c in feed_in:
        assert c.status in {"confirmed", "assumed", "missing"}
        assert (c.value is None) == (c.status == "missing")


@pytest.mark.parametrize(("profile", "index"), COMPONENT_CASES_2027)
def test_2027_unconfirmed_component_reason_or_notice(profile, index):
    kind = profile.components[index].kind
    result = assess_tariffs(None, Resolution(profile, False, ()), profile.valid_from)
    reason = f"unconfirmed_supplier_profile:{kind}"
    if kind in NOTICE_ONLY_KINDS:
        assert reason not in result.reasons
        assert reason in result.notices
    else:
        assert reason in result.reasons
        assert reason not in result.notices
    assert not result.confirmed


@pytest.mark.parametrize(("profile", "index"), COMPONENT_CASES_2027)
def test_2027_unconfirmed_component_equals_removed_component(profile, index):
    profile = _isolated(profile, index)
    stripped = _without_component(profile, index)
    for market in (MARKET_DIRECTION, MARKET_FLOOR):
        assert _core(_price(profile, market)) == _core(_price(stripped, market))
