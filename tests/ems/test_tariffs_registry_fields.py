"""Per-supplier, per-field pins for the bundled registry (public data only).

``EXPECTED`` is the single source of truth: one row per (supplier, valid_from)
profile and per (kind, condition) component with value, direction, VAT basis and
confirmation state. Rows whose ``confirmed`` flag is False are supplier terms
whose figure or VAT basis is explicitly unconfirmed; they are not asserted as
facts. ``check_table`` returns problems that name the row, so a flipped sign or
a missing row is easy to find.
"""

from __future__ import annotations

import dataclasses
import warnings
from datetime import date
from urllib.parse import urlparse

import pytest

from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    COMPONENT_KINDS,
    Registry,
    direction_of,
    load_bundled,
)

D = date.fromisoformat
ROW = tuple[str, date]
CompKey = tuple[str, str | None]

# (value, direction, incl_vat, confirmed); value None = deliberately missing
EXPECTED: dict[ROW, dict[CompKey, tuple[float | None, str, bool, bool]]] = {
    ("frank-energie", D("2026-01-01")): {
        ("purchase_markup", None): (0.01815, "supplier_cost", True, False),
        ("feed_in_markup", None): (0.01815, "compensation", True, False),
        # VAT basis corrected to incl. 21% by #2338; still unconfirmed.
        ("fixed_monthly", None): (7.25, "fixed_cost", True, False),
        ("feed_in_bonus", "frank_panel_control_daytime"): (
            0.15,
            "conditional_bonus",
            False,
            False,
        ),
    },
    ("frank-energie", D("2027-01-01")): {
        ("purchase_markup", None): (0.01815, "supplier_cost", True, True),
        ("fixed_monthly", None): (7.25, "fixed_cost", True, True),
        ("feed_in_markup", None): (0.5, "compensation", False, True),
        # Second feed_in_markup of the profile, keyed by its unit (see _ckey).
        ("feed_in_markup", "eur_per_kwh"): (0.01815, "compensation", True, True),
        # unconfirmed, added by #4698
        ("feed_in_bonus", "frank_panel_control_daytime"): (
            0.15,
            "conditional_bonus",
            False,
            False,
        ),
    },
    ("zonneplan", D("2026-01-01")): {
        ("feed_in_markup", None): (0.02, "compensation", True, True),
        ("feed_in_bonus", "daytime_positive_price"): (
            0.1,
            "conditional_bonus",
            False,
            True,
        ),
        # Only fixed feed-in costs are excluded explicitly: unconfirmed 0.0 (#3367).
        ("feed_in_fee_per_kwh", None): (0.0, "cost", True, False),
    },
    ("zonneplan", D("2027-01-01")): {
        ("feed_in_markup", None): (0.02, "compensation", True, True),
        ("feed_in_bonus", "daytime_positive_price"): (
            0.1,
            "conditional_bonus",
            False,
            True,
        ),
        # Published incl. VAT and stated to continue from 2027 (#2647).
        ("purchase_markup", None): (0.02, "supplier_cost", True, True),
        # Source states neither VAT basis nor year; unconfirmed (#3188).
        ("fixed_monthly", None): (6.25, "fixed_cost", True, False),
        # Supplier states it never charges feed-in costs: confirmed 0.0 (#3835).
        ("feed_in_fee_per_kwh", None): (0.0, "cost", True, True),
    },
    ("tibber", D("2026-09-01")): {
        ("purchase_markup", None): (0.018, "supplier_cost", True, False),
        ("fixed_monthly", None): (6.99, "fixed_cost", True, False),
        ("feed_in_fee_per_kwh", None): (0.018, "cost", True, True),
    },
    ("tibber", D("2027-01-01")): {
        ("purchase_markup", None): (0.018, "supplier_cost", True, False),
        ("fixed_monthly", None): (6.99, "fixed_cost", True, False),
        # Assumed from the primary page's 2026 fee; no 2027 statement (#3051).
        ("feed_in_fee_per_kwh", None): (0.018, "cost", True, False),
    },
    ("anwb-energie", D("2026-01-01")): {
        ("fixed_monthly", None): (8.5, "fixed_cost", True, False),
        ("purchase_markup", None): (0.018, "supplier_cost", True, False),
    },
    ("anwb-energie", D("2027-01-01")): {
        ("purchase_markup", None): (0.017, "supplier_cost", True, False),
        ("feed_in_fee_per_kwh", None): (0.0, "cost", True, True),
        # No 2027 amount published (#2647): missing, null, never 0.
        ("fixed_monthly", None): (None, "fixed_cost", False, False),
    },
    ("nextenergy", D("2026-01-01")): {
        ("purchase_markup", None): (0.021, "supplier_cost", True, False),
        # Unconfirmed 7.99 per the NextEnergy page, replaces 5.99 (#3367).
        ("fixed_monthly", None): (7.99, "fixed_cost", True, False),
    },
    ("nextenergy", D("2027-01-01")): {
        ("feed_in_fee_per_kwh", None): (0.0, "cost", True, True),
        ("feed_in_markup", None): (0.5, "compensation", False, True),
        # Set per customer in the contract confirmation (#2647): missing.
        ("purchase_markup", None): (None, "supplier_cost", False, False),
        ("fixed_monthly", None): (None, "fixed_cost", False, False),
        # Unconfirmed Zonnebonus cap, EUR per contract year (#4019).
        ("feed_in_bonus", "no_battery_v2g_wind"): (
            75.0,
            "conditional_bonus",
            True,
            False,
        ),
    },
}

# Host of the profile-level source URL per profile.
SOURCE_HOST: dict[ROW, str] = {
    ("frank-energie", D("2026-01-01")): "frankenergie.nl",
    ("frank-energie", D("2027-01-01")): "frankenergie.nl",
    ("zonneplan", D("2026-01-01")): "www.zonneplan.nl",
    ("zonneplan", D("2027-01-01")): "www.zonneplan.nl",
    ("tibber", D("2026-09-01")): "tibber.com",
    ("tibber", D("2027-01-01")): "tibber.com",
    ("anwb-energie", D("2026-01-01")): "www.anwb.nl",
    ("anwb-energie", D("2027-01-01")): "www.anwb.nl",
    ("nextenergy", D("2026-01-01")): "www.nextenergy.nl",
    ("nextenergy", D("2027-01-01")): "www.nextenergy.nl",
}

# Positive for the customer (money paid out per exported kWh).
COMPENSATION_ROWS = [
    ("frank-energie", D("2026-01-01")),
    ("zonneplan", D("2026-01-01")),
    ("zonneplan", D("2027-01-01")),
]


def _name(row: ROW, key: CompKey | None = None) -> str:
    base = f"{row[0]}@{row[1]}"
    return base if key is None else f"{base}/{key[0]}[{key[1]}]"


def _ckey(p, c) -> CompKey:
    """(kind, condition); a per-kWh feed_in_markup next to a fraction floor is
    keyed by its unit, because the two share kind and condition."""
    if (
        c.kind == "feed_in_markup"
        and c.unit == "eur_per_kwh"
        and any(o.kind == c.kind and o.unit != c.unit for o in p.components)
    ):
        return (c.kind, c.unit)
    return (c.kind, c.condition)


def check_table(registry: Registry) -> list[str]:
    """Return every mismatch between the registry and ``EXPECTED``."""
    problems: list[str] = []
    seen: set[ROW] = set()
    for p in registry.profiles:
        row = (p.supplier_id, p.valid_from)
        seen.add(row)
        expected = EXPECTED.get(row)
        if expected is None:
            problems.append(f"{_name(row)}: profile has no EXPECTED row")
            continue
        host = SOURCE_HOST.get(row)
        if host is None:
            problems.append(f"{_name(row)}: profile has no SOURCE_HOST row")
        elif urlparse(p.source.url).hostname != host:
            problems.append(f"{_name(row)}: source host is not {host}")
        actual = {_ckey(p, c): c for c in p.components}
        for key in sorted(actual.keys() - expected.keys(), key=str):
            problems.append(f"{_name(row, key)}: component has no EXPECTED row")
        for key in sorted(expected.keys() - actual.keys(), key=str):
            problems.append(f"{_name(row, key)}: expected component is missing")
        for key in expected.keys() & actual.keys():
            c = actual[key]
            value, direction, incl_vat, confirmed = expected[key]
            if direction_of(c.kind) != direction:
                problems.append(
                    f"{_name(row, key)}: direction "
                    f"{direction_of(c.kind)} not {direction}"
                )
            if c.value != value:
                problems.append(f"{_name(row, key)}: value {c.value} != {value}")
            if c.incl_vat != incl_vat:
                problems.append(
                    f"{_name(row, key)}: incl_vat {c.incl_vat} != {incl_vat}"
                )
            if c.confirmed != confirmed:
                problems.append(
                    f"{_name(row, key)}: confirmed {c.confirmed} != {confirmed}"
                )
    for row in sorted(EXPECTED.keys() - seen):
        problems.append(f"{_name(row)}: EXPECTED row has no bundled profile")
    return problems


@pytest.fixture(scope="module")
def registry() -> Registry:
    return load_bundled()


def test_bundled_registry_matches_table(registry):
    assert check_table(registry) == []


def test_every_profile_has_https_source_and_retrieval_date(registry):
    for p in registry.profiles:
        row = _name((p.supplier_id, p.valid_from))
        assert urlparse(p.source.url).scheme == "https", row
        assert urlparse(p.source.url).hostname, row
        assert isinstance(p.source.retrieved_at, date), row


def test_component_level_sources_are_https_and_dated_together(registry):
    for p in registry.profiles:
        for c in p.components:
            name = _name((p.supplier_id, p.valid_from), (c.kind, c.condition))
            assert (c.source_url is None) == (c.source_date is None), name
            if c.source_url is not None:
                assert urlparse(c.source_url).scheme == "https", name


def test_confirmed_component_has_note_or_source(registry):
    for p in registry.profiles:
        for c in p.components:
            if c.confirmed:
                name = _name((p.supplier_id, p.valid_from), (c.kind, c.condition))
                assert (c.note or "").strip() or c.source_url, name
                assert p.source.url, name


def test_confirmed_component_states_vat_basis_in_table():
    """Every row carries an explicit VAT flag and confirmation state."""
    for row, comps in EXPECTED.items():
        for key, (_value, _direction, incl_vat, confirmed) in comps.items():
            assert isinstance(incl_vat, bool), _name(row, key)
            assert isinstance(confirmed, bool), _name(row, key)


def test_unconfirmed_vat_basis_is_recorded_for_frank_2026(registry):
    frank = EXPECTED[("frank-energie", D("2026-01-01"))]
    assert frank[("purchase_markup", None)][3] is False
    assert frank[("fixed_monthly", None)][3] is False
    assert not check_table(registry)


def test_no_unknown_kind_in_registry_or_table(registry):
    for p in registry.profiles:
        for c in p.components:
            assert c.kind in COMPONENT_KINDS
    for row, comps in EXPECTED.items():
        for kind, _cond in comps:
            assert kind in COMPONENT_KINDS, _name(row)


@pytest.mark.parametrize("row", COMPENSATION_ROWS, ids=lambda r: _name(r))
def test_compensation_rows_are_positive_for_the_customer(registry, row):
    p = next(p for p in registry.profiles if (p.supplier_id, p.valid_from) == row)
    (c,) = [c for c in p.components if c.kind == "feed_in_markup"]
    assert direction_of(c.kind) == "compensation"
    assert c.value is not None and c.value > 0
    # An explicit 0.0 fee (Zonneplan, #3367) is no cost; a positive one would be.
    assert not any(c.kind == "feed_in_fee_per_kwh" and c.value for c in p.components)


def test_tibber_2026_fee_is_a_cost(registry):
    p = next(
        p
        for p in registry.profiles
        if (p.supplier_id, p.valid_from) == ("tibber", D("2026-09-01"))
    )
    (c,) = [c for c in p.components if c.kind == "feed_in_fee_per_kwh"]
    assert c.value == 0.018
    assert direction_of(c.kind) == "cost"


def _flip(registry: Registry, row: ROW, old: str, new: str) -> Registry:
    profiles = []
    for p in registry.profiles:
        if (p.supplier_id, p.valid_from) == row:
            comps = tuple(
                dataclasses.replace(c, kind=new) if c.kind == old else c
                for c in p.components
            )
            p = dataclasses.replace(p, components=comps)
        profiles.append(p)
    return dataclasses.replace(registry, profiles=tuple(profiles))


@pytest.mark.parametrize("row", COMPENSATION_ROWS, ids=lambda r: _name(r))
def test_mutation_beta62_flipped_sign_fails_and_names_row(registry, row):
    mutated = _flip(registry, row, "feed_in_markup", "feed_in_fee_per_kwh")
    problems = check_table(mutated)
    assert problems
    assert any(_name(row) in msg for msg in problems), problems


def test_unlisted_profile_and_component_fail_the_table(registry):
    extra_comp = dataclasses.replace(
        registry.profiles[0].components[0], kind="feed_in_bonus", condition="x"
    )
    p0 = dataclasses.replace(
        registry.profiles[0],
        components=(*registry.profiles[0].components, extra_comp),
    )
    problems = check_table(
        dataclasses.replace(registry, profiles=(p0, *registry.profiles[1:]))
    )
    assert any("component has no EXPECTED row" in m for m in problems)
    p1 = dataclasses.replace(registry.profiles[0], supplier_id="new-supplier")
    problems = check_table(
        dataclasses.replace(registry, profiles=(p1, *registry.profiles[1:]))
    )
    assert any("new-supplier" in m and "no EXPECTED row" in m for m in problems)


_FEE_WORDS = ("inkoopvergoeding", "terugleverbonus")
_MARKUP_WORDS = ("verkoopvergoeding", "terugleverkosten")


def test_note_keywords_are_advisory_only(registry):
    """Warn on suspicious wording; the table decides, this never fails."""
    for p in registry.profiles:
        for c in p.components:
            note = (c.note or "").lower()
            words = {"feed_in_fee_per_kwh": _FEE_WORDS, "feed_in_markup": _MARKUP_WORDS}
            hit = [w for w in words.get(c.kind, ()) if w in note]
            if hit:
                warnings.warn(
                    f"{_name((p.supplier_id, p.valid_from), (c.kind, c.condition))}: "
                    f"note mentions {hit}; the EXPECTED table decides the sign",
                    stacklevel=1,
                )


def test_nextenergy_2027_zonnebonus_is_an_unconfirmed_cap():
    # Issue #4019: only the cap is published; it is never a confirmed rate.
    from custom_components.alpha_ems_manager.ems.tariffs.registry import load_bundled

    prof = next(
        p
        for p in load_bundled().profiles
        if p.supplier_id == "nextenergy" and p.valid_from.year == 2027
    )
    bonus = [c for c in prof.components if c.kind == "feed_in_bonus"]
    assert len(bonus) == 1
    c = bonus[0]
    assert (c.value, c.unit, c.confirmed) == (75.0, "eur_per_contract_year_max", False)
    assert c.status == "assumed"
    assert c.source_url == "https://www.nextenergy.nl/2027"
    assert "percentage" in c.note and "battery" in c.note
    fee = next(x for x in prof.components if x.kind == "feed_in_fee_per_kwh")
    assert "No feed_in_bonus" not in fee.note
