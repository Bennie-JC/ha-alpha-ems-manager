"""Tests for the supplier registry loader (invented data only)."""

from __future__ import annotations

import copy
import dataclasses
import json
import subprocess
import sys
from datetime import UTC, date, datetime
from itertools import pairwise
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.tariffs.calculator import (
    supplier_quarter_tariffs,
)
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    BUNDLED_PATH,
    COMPONENT_KINDS,
    KIND_DIRECTION,
    LegalRate,
    direction_of,
    feed_in_sign,
    load_bundled,
    load_effective,
    load_registry,
    next_profile_after,
    profile_at,
)

DATA = Path(__file__).parent / "data" / "registry_example.json"


def _doc() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


def test_example_loads_into_frozen_dataclasses():
    reg = load_registry(_doc())
    assert reg.schema_version == 1
    assert len(reg.profiles) == 2
    first = reg.profiles[0]
    assert first.components[0].kind == "purchase_markup"
    assert first.valid_to == date(2027, 1, 1)
    assert reg.profiles[1].valid_to is None
    with pytest.raises(dataclasses.FrozenInstanceError):
        first.version = 9  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        reg.data_version = 9  # type: ignore[misc]


def _mut(fn):
    doc = copy.deepcopy(_doc())
    fn(doc)
    return doc


@pytest.mark.parametrize(
    ("mutate", "field"),
    [
        (lambda d: d["profiles"][0]["components"][0].update(kind="bogus"), "kind"),
        (
            lambda d: d["profiles"][0]["components"][0].update(value=float("nan")),
            "value",
        ),
        (
            lambda d: d["profiles"][0]["components"][0].update(value=float("inf")),
            "value",
        ),
        (
            lambda d: d["profiles"][0]["components"][0].update(value=-0.01),
            r"components\[0\]\.value",
        ),
        (
            lambda d: d["profiles"][0]["components"].append(
                dict(d["profiles"][0]["components"][0])
            ),
            r"components\[\d+\] repeats kind",
        ),
        (lambda d: d["profiles"][0].update(valid_from="2026-13-01"), "valid_from"),
        (lambda d: d["profiles"][0].update(valid_to="2025-01-01"), "valid_to"),
        (lambda d: d.update(schema_version=3), "schema_version"),
        (
            lambda d: d["profiles"][0]["source"].update(url="http://example.invalid"),
            "url",
        ),
        (lambda d: d["profiles"][0].update(resolution="day"), "resolution"),
        (
            lambda d: d["profiles"][0].update(battery_double_tax="maybe"),
            "battery_double_tax",
        ),
        (lambda d: d.update(generated_at="yesterday"), "generated_at"),
        (lambda d: d.update(data_version="1"), "data_version"),
        (lambda d: d["profiles"][1].update(valid_from="2026-06-01"), "overlap"),
        (lambda d: d["profiles"][0].update(valid_to=None), "overlap"),
    ],
)
def test_invalid_documents_raise_naming_the_field(mutate, field):
    with pytest.raises(ValueError, match=field):
        load_registry(_mut(mutate))


def test_profile_at_honours_exclusive_valid_to():
    reg = load_registry(_doc())
    assert (
        profile_at(reg, "example-energy", "dynamic-basic", date(2026, 12, 31)).version
        == 1
    )
    assert (
        profile_at(reg, "example-energy", "dynamic-basic", date(2027, 1, 1)).version
        == 2
    )


def test_profile_at_none_for_gap_and_unknown():
    doc = _mut(lambda d: d["profiles"][1].update(valid_from="2027-03-01"))
    reg = load_registry(doc)
    assert profile_at(reg, "example-energy", "dynamic-basic", date(2027, 2, 1)) is None
    assert profile_at(reg, "example-energy", "dynamic-basic", date(2025, 1, 1)) is None
    assert profile_at(reg, "nobody", "dynamic-basic", date(2026, 5, 1)) is None
    assert profile_at(reg, "example-energy", "other", date(2026, 5, 1)) is None


def test_next_profile_after_picks_the_smallest_later_valid_from():
    reg = load_registry(_doc())
    nxt = next_profile_after(reg, "example-energy", "dynamic-basic", date(2026, 5, 1))
    assert nxt is not None and nxt.version == 2
    # The day a profile starts is not "after" it.
    assert (
        next_profile_after(reg, "example-energy", "dynamic-basic", date(2027, 1, 1))
        is None
    )
    assert next_profile_after(reg, "nobody", "dynamic-basic", date(2026, 5, 1)) is None
    assert next_profile_after(reg, "example-energy", "other", date(2026, 5, 1)) is None


def test_next_profile_after_on_the_bundled_registry():
    reg = load_bundled()
    nxt = next_profile_after(reg, "frank-energie", "dynamic", date(2026, 12, 31))
    assert nxt is not None and nxt.valid_from == date(2027, 1, 1)
    assert next_profile_after(reg, "frank-energie", "dynamic", date(2027, 1, 1)) is None


def test_module_imports_nothing_from_homeassistant():
    code = (
        "import sys, importlib.util;"
        "spec = importlib.util.spec_from_file_location('r', sys.argv[1]);"
        "m = importlib.util.module_from_spec(spec); sys.modules['r'] = m;"
        "spec.loader.exec_module(m);"
        "assert not any(k.split('.')[0]=='homeassistant' for k in sys.modules)"
    )
    path = (
        Path(__file__).parents[2]
        / "custom_components/alpha_ems_manager/ems/tariffs/registry.py"
    )
    subprocess.run([sys.executable, "-I", "-c", code, str(path)], check=True)
    assert "homeassistant" not in path.read_text(encoding="utf-8")


# --- bundled data -----------------------------------------------------------


def test_bundled_file_is_present_in_the_package():
    assert BUNDLED_PATH.is_file()
    assert BUNDLED_PATH.parent.name == "data"
    assert BUNDLED_PATH.parent.parent.name == "tariffs"


def test_bundled_loads_with_source_and_date_on_every_profile():
    reg = load_bundled()
    assert {p.supplier_id for p in reg.profiles} == {
        "frank-energie",
        "zonneplan",
        "tibber",
        "anwb-energie",
        "nextenergy",
    }
    for profile in reg.profiles:
        assert profile.source.url.startswith("https://")
        assert profile.source.retrieved_at >= date(2026, 12, 11)
        if profile.valid_from < date(2027, 1, 1):
            assert profile.components


def test_bundled_confirmed_only_with_official_site_source():
    official = (
        "frankenergie.nl",
        "zonneplan.nl",
        "tibber.com",
        "anwb.nl",
        "nextenergy.nl",
    )
    for profile in load_bundled().profiles:
        if any(c.confirmed for c in profile.components):
            assert any(host in profile.source.url for host in official)


OFFICIAL_HOSTS = frozenset(
    {
        "frankenergie.nl",
        "www.frankenergie.nl",
        "www.zonneplan.nl",
        "tibber.com",
        "www.anwb.nl",
        "www.nextenergy.nl",
    }
)


def test_bundled_confirmed_components_have_official_host_and_date():
    from urllib.parse import urlsplit

    for profile in load_bundled().profiles:
        for comp in profile.components:
            if not comp.confirmed:
                continue
            url = comp.source_url or profile.source.url
            assert urlsplit(url).hostname in OFFICIAL_HOSTS, (profile, comp.kind)
            assert comp.source_url is None or comp.source_date is not None
            assert profile.source.retrieved_at is not None


def test_bundled_unconfirmed_values_are_never_zero_placeholders():
    for profile in load_bundled().profiles:
        for comp in profile.components:
            if comp.status == "missing":
                assert comp.value is None
            if not comp.confirmed:
                assert comp.note


@pytest.mark.parametrize(
    "supplier", ["frank-energie", "zonneplan", "tibber", "anwb-energie", "nextenergy"]
)
def test_bundled_every_supplier_has_a_2027_profile_with_feed_in_status(supplier):
    profile = profile_at(load_bundled(), supplier, "dynamic", date(2027, 1, 1))
    assert profile is not None
    kinds = {c.kind for c in profile.components}
    assert kinds & {"feed_in_fee_per_kwh", "feed_in_markup", "feed_in_fee_fixed_month"}


@pytest.mark.parametrize(
    "supplier",
    ["frank-energie", "zonneplan"],
)
def test_bundled_profile_at_both_sides_of_2027(supplier):
    reg = load_bundled()
    before = profile_at(reg, supplier, "dynamic", date(2026, 12, 31))
    after = profile_at(reg, supplier, "dynamic", date(2027, 1, 1))
    assert before is not None
    assert after is not None
    assert before.valid_to == date(2027, 1, 1)
    assert after.valid_from == date(2027, 1, 1)
    assert before is not after


def test_bundled_zonneplan_values_are_feed_in_only():
    reg = load_bundled()
    profile = profile_at(reg, "zonneplan", "dynamic", date(2026, 12, 12))
    kinds = {c.kind: c for c in profile.components}
    assert kinds["feed_in_markup"].value == 0.02
    # Only an unconfirmed explicit 0.0 fee (#3367), never a positive cost.
    assert kinds["feed_in_fee_per_kwh"].value == 0.0
    assert not kinds["feed_in_fee_per_kwh"].confirmed
    assert "purchase_markup" not in kinds
    assert kinds["feed_in_bonus"].condition == "daytime_positive_price"


def test_bundled_frank_2027_is_a_confirmed_lower_bound():
    reg = load_bundled()
    profile = profile_at(reg, "frank-energie", "dynamic", date(2027, 6, 1))
    kinds = {
        c.kind: c
        for c in profile.components
        if c.unit != "eur_per_kwh" or c.kind != "feed_in_markup"
    }
    assert kinds["feed_in_markup"].value == 0.5
    assert kinds["feed_in_markup"].confirmed
    assert "minimaal 50 procent" in kinds["feed_in_markup"].note
    assert set(kinds) == {
        "feed_in_markup",
        "purchase_markup",
        "fixed_monthly",
        "feed_in_bonus",  # unconfirmed (#4698)
    }


def test_bundled_frank_2026_purchase_compensation_is_a_feed_in_markup():
    reg = load_bundled()
    profile = profile_at(reg, "frank-energie", "dynamic", date(2026, 6, 1))
    kinds = {c.kind: c for c in profile.components}
    assert "feed_in_fee_per_kwh" not in kinds
    assert kinds["feed_in_markup"].value == 0.01815
    assert kinds["feed_in_markup"].unit == "eur_per_kwh"
    assert not kinds["feed_in_markup"].confirmed
    bonus = kinds["feed_in_bonus"]
    assert (bonus.value, bonus.unit, bonus.confirmed) == (0.15, "fraction", False)
    assert bonus.condition == "frank_panel_control_daytime"


def _frank_2026():
    reg = load_bundled()
    profile = profile_at(reg, "frank-energie", "dynamic", date(2026, 6, 1))
    return reg, profile, {c.kind: c for c in profile.components}


def test_frank_2026_purchase_markup_pins_value_vat_and_source():
    _, _, kinds = _frank_2026()
    c = kinds["purchase_markup"]
    assert c.value == 0.01815
    assert c.incl_vat is True
    assert c.confirmed is False
    assert c.source_url == "https://www.frankenergie.nl/nl/bang-voor-dynamisch5"
    assert c.source_date == date(2026, 12, 16)
    assert "43.56" in c.note


def test_frank_2026_feed_in_markup_pins_value_vat_and_source():
    _, _, kinds = _frank_2026()
    c = kinds["feed_in_markup"]
    assert c.value == 0.01815
    assert c.incl_vat is True
    assert c.confirmed is False
    assert c.source_url.startswith("https://frankenergie.nl/")
    assert c.source_date == date(2026, 12, 13)


def test_frank_2026_fixed_monthly_is_unconfirmed_and_pinned():
    _, _, kinds = _frank_2026()
    c = kinds["fixed_monthly"]
    # #4698: 7.00 -> 7.25 from the compare page (catalogue check 2026-12-28).
    assert (c.value, c.unit, c.incl_vat) == (7.25, "eur", True)
    assert c.confirmed is False
    assert c.status == "assumed"
    assert c.source_url == (
        "https://frankenergie.nl/nl/dynamisch-energiecontract/"
        "dynamisch-energiecontract-vergelijken"
    )
    assert c.source_date == date(2026, 12, 28)
    assert "confirmed" in c.note


def test_frank_2026_notes_state_vat_basis_and_both_sources():
    _, _, kinds = _frank_2026()
    for kind in ("purchase_markup", "fixed_monthly"):
        note = kinds[kind].note
        assert "incl. 21% VAT" in note
        assert "Frank itself states no VAT basis" in note
        assert "bang-voor-dynamisch5 (checked 2026-12-16)" in note
        assert "jouweigenenergie.nl/en/energieprijzen/ (checked 2026-12-14" in note


def test_frank_2027_purchase_and_fixed_monthly_confirmed():
    reg = load_bundled()
    p = profile_at(reg, "frank-energie", "dynamic", date(2027, 6, 1))
    # The per-kWh feed_in_markup (#3569) is pinned in the Frank 2027 boundary test.
    by_kind = {
        c.kind: c
        for c in p.components
        if not (c.kind == "feed_in_markup" and c.unit == "eur_per_kwh")
    }
    assert set(by_kind) == {
        "feed_in_markup",
        "purchase_markup",
        "fixed_monthly",
        "feed_in_bonus",  # unconfirmed (#4698)
    }
    pm = by_kind["purchase_markup"]
    assert (pm.value, pm.unit, pm.incl_vat) == (0.01815, "eur_per_kwh", True)
    assert (pm.confirmed, pm.status) == (True, "confirmed")
    assert pm.source_url == "https://www.frankenergie.nl/nl/bang-voor-dynamisch5"
    assert str(pm.source_date) == "2026-12-21"
    assert "Inkoopvergoeding van €0,0182 per kWh" in pm.note
    assert "no 2027-specific amount" in pm.note
    assert "selectra.nl" in pm.note
    fm = by_kind["fixed_monthly"]
    assert (fm.value, fm.unit, fm.incl_vat) == (7.25, "eur", True)
    assert (fm.confirmed, fm.status) == (True, "confirmed")
    assert fm.source_url == (
        "https://www.frankenergie.nl/nl/dynamisch-energiecontract/"
        "dynamisch-energiecontract-vergelijken"
    )
    assert str(fm.source_date) == "2026-12-21"
    assert "April 2026" in fm.note
    assert "non-blocking" in fm.note
    assert "Vaste leveringsvergoeding (€/m) | € 7,25" in fm.note
    assert "no VAT basis" in fm.note
    assert "no explicit 2027 statement" in fm.note
    assert by_kind["feed_in_markup"].value == 0.5  # the fraction floor


def test_frank_2026_confirmed_fixed_and_markup_vat_conversion():
    reg, profile, _ = _frank_2026()
    start = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)

    def tariff(fixed_incl_vat):
        comps = tuple(
            dataclasses.replace(
                c,
                confirmed=True,
                incl_vat=fixed_incl_vat if c.kind == "fixed_monthly" else c.incl_vat,
            )
            if c.kind in ("fixed_monthly", "purchase_markup")
            else c
            for c in profile.components
        )
        new = dataclasses.replace(
            reg, profiles=(dataclasses.replace(profile, components=comps),)
        )
        (t,) = supplier_quarter_tariffs(
            [0.10],
            [start],
            new,
            "frank-energie",
            "dynamic",
            UTC,
            energy_tax_excl=0.1,
            vat=0.21,
        )
        return t

    t = tariff(True)
    assert t.fixed_monthly_eur == pytest.approx(7.25)
    assert tariff(False).fixed_monthly_eur == pytest.approx(7.25 * 1.21)
    # incl-VAT markup is divided by 1.21 to excl. VAT, then VAT is added back.
    assert t.import_price == pytest.approx((0.10 + 0.01815 / 1.21 + 0.1) * 1.21)


def test_frank_2026_unconfirmed_fixed_monthly_stays_out_of_the_calculator():
    reg, _, _ = _frank_2026()
    start = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
    (t,) = supplier_quarter_tariffs(
        [0.10],
        [start],
        reg,
        "frank-energie",
        "dynamic",
        UTC,
        energy_tax_excl=0.1,
        vat=0.21,
    )
    assert t.fixed_monthly_eur == 0


def test_frank_2026_markup_is_added_to_the_export_price_when_confirmed():
    reg = load_bundled()
    profile = profile_at(reg, "frank-energie", "dynamic", date(2026, 6, 1))
    start = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)

    def export(prof):
        new = dataclasses.replace(reg, profiles=(prof,))
        (t,) = supplier_quarter_tariffs(
            [0.10],
            [start],
            new,
            "frank-energie",
            "dynamic",
            UTC,
            energy_tax_excl=0.1,
            vat=0.21,
        )
        return t.net_feed_in

    # Unconfirmed: nothing counts, the bonus never changes a price.
    assert export(profile) == pytest.approx(0.10)
    comps = tuple(
        dataclasses.replace(c, confirmed=True) if c.kind == "feed_in_markup" else c
        for c in profile.components
    )
    confirmed = dataclasses.replace(profile, components=comps)
    assert export(confirmed) == pytest.approx(0.11815)


def test_bundled_other_suppliers_are_unconfirmed_unless_individually_sourced():
    reg = load_bundled()
    others = [
        p
        for p in reg.profiles
        if p.supplier_id in {"tibber", "anwb-energie", "nextenergy"}
        and p.valid_from < date(2027, 1, 1)
    ]
    assert {p.supplier_id for p in others} == {"tibber", "anwb-energie", "nextenergy"}
    for profile in others:
        for comp in profile.components:
            # Confirmed ones carry their own official source URL and date;
            # anything else must explain why it is unconfirmed.
            if comp.confirmed:
                assert comp.source_url and comp.source_date
            assert comp.note


def test_bundled_tibber_conflicting_markup_is_noted_not_picked_silently():
    reg = load_bundled()
    profile = profile_at(reg, "tibber", "dynamic", date(2026, 12, 12))
    kinds = {c.kind: c for c in profile.components}
    assert kinds["purchase_markup"].value == 0.018
    assert "0.0248" in kinds["purchase_markup"].note
    assert kinds["fixed_monthly"].value == 6.99
    assert profile_at(reg, "tibber", "dynamic", date(2026, 8, 31)) is None


def test_bundled_tibber_2027_feed_in_fee_is_assumed_and_unconfirmed():
    reg = load_bundled()
    profile = profile_at(reg, "tibber", "dynamic", date(2027, 3, 1))
    fee = next(c for c in profile.components if c.kind == "feed_in_fee_per_kwh")
    assert fee.value == 0.018
    assert fee.incl_vat is True
    assert fee.confirmed is False
    assert fee.status == "assumed"
    assert fee.source_url == "https://tibber.com/nl/energiecontract"
    assert "verkoopvergoeding" in fee.note

    start = datetime(2027, 3, 1, 10, 0, tzinfo=UTC)

    def tariff(registry):
        (t,) = supplier_quarter_tariffs(
            [0.10],
            [start],
            registry,
            "tibber",
            "dynamic",
            UTC,
            energy_tax_excl=0.1,
            vat=0.21,
        )
        return t

    # Unconfirmed: the diagnostics list it and it does not move the price.
    t = tariff(reg)
    assert "feed_in_fee_per_kwh" in t.unconfirmed_kinds
    assert t.net_feed_in == pytest.approx(0.10)
    # Once confirmed, the feed-in price is the market price minus the fee.
    comps = tuple(
        dataclasses.replace(c, confirmed=True) if c is fee else c
        for c in profile.components
    )
    confirmed = dataclasses.replace(
        reg,
        profiles=tuple(
            dataclasses.replace(p, components=comps) if p is profile else p
            for p in reg.profiles
        ),
    )
    assert tariff(confirmed).net_feed_in == pytest.approx(0.10 - 0.018)


def test_load_effective_without_override_is_bundled():
    reg, state = load_effective(None)
    assert reg == load_bundled()
    assert (state.source, state.reason) == ("bundled", None)


def test_load_effective_uses_a_valid_override(tmp_path):
    doc = _doc()
    doc["data_version"] = 424242
    path = tmp_path / "o.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    reg, state = load_effective(path)
    assert reg.data_version == 424242
    assert (state.source, state.reason) == ("override", None)


def test_load_effective_falls_back_on_invalid_override(tmp_path):
    path = tmp_path / "o.json"
    path.write_text("[1, 2", encoding="utf-8")
    reg, state = load_effective(path)
    assert reg == load_bundled()
    assert (state.source, state.reason) == ("bundled", "override_invalid")
    _, missing = load_effective(tmp_path / "absent.json")
    assert missing.reason == "override_missing"


def test_every_supplier_profile_chain_is_continuous_and_open_ended():
    reg = load_bundled()
    by_supplier: dict[str, list] = {}
    for profile in reg.profiles:
        by_supplier.setdefault(profile.supplier_id, []).append(profile)
    assert set(by_supplier) == {
        "frank-energie",
        "zonneplan",
        "tibber",
        "anwb-energie",
        "nextenergy",
    }
    for supplier, profiles in by_supplier.items():
        ordered = sorted(profiles, key=lambda p: p.valid_from)
        for prev, cur in pairwise(ordered):
            assert prev.valid_to == cur.valid_from, supplier
        assert ordered[-1].valid_to is None, supplier
        assert ordered[-1].valid_from == date(2027, 1, 1), supplier
        assert profile_at(reg, supplier, "dynamic", date(2027, 6, 1)) is ordered[-1]


def test_continuity_check_fails_when_a_2027_profile_is_removed():
    reg = load_bundled()
    kept = [
        p
        for p in reg.profiles
        if not (p.supplier_id == "tibber" and p.valid_from == date(2027, 1, 1))
    ]
    tibber = sorted(
        (p for p in kept if p.supplier_id == "tibber"), key=lambda p: p.valid_from
    )
    assert tibber[-1].valid_to is not None  # no longer open-ended
    assert (
        profile_at(
            dataclasses.replace(reg, profiles=tuple(kept)),
            "tibber",
            "dynamic",
            date(2027, 1, 1),
        )
        is None
    )


def test_bundled_2027_confirmed_components_only_carry_known_values():
    reg = load_bundled()
    got = {}
    for supplier in (
        "frank-energie",
        "zonneplan",
        "tibber",
        "anwb-energie",
        "nextenergy",
    ):
        profile = profile_at(reg, supplier, "dynamic", date(2027, 1, 1))
        assert profile is not None
        got[supplier] = {
            c.kind: c.value
            for c in profile.components
            # Frank 2027 has a second per-kWh feed_in_markup (#3569).
            if not (
                supplier == "frank-energie"
                and c.unit == "eur_per_kwh"
                and c.kind == "feed_in_markup"
            )
        }
        # Components whose value or VAT basis is not established stay in the
        # profile as unconfirmed (assumed) entries; see the pinned set below.
    assert got["frank-energie"] == {
        "feed_in_markup": 0.5,
        "purchase_markup": 0.01815,
        "fixed_monthly": 7.25,
        "feed_in_bonus": 0.15,  # unconfirmed (#4698)
    }
    assert got["zonneplan"] == {
        "feed_in_markup": 0.02,
        "feed_in_bonus": 0.1,
        "purchase_markup": 0.02,
        "fixed_monthly": 6.25,
        "feed_in_fee_per_kwh": 0.0,  # unconfirmed (#3367)
    }
    assert got["tibber"] == {
        "purchase_markup": 0.018,
        "fixed_monthly": 6.99,
        "feed_in_fee_per_kwh": 0.018,
    }
    assert got["anwb-energie"] == {
        "purchase_markup": 0.017,
        "feed_in_fee_per_kwh": 0.0,
        "fixed_monthly": None,
    }
    assert got["nextenergy"] == {
        "feed_in_fee_per_kwh": 0.0,
        "feed_in_markup": 0.5,
        "purchase_markup": None,
        "fixed_monthly": None,
        "feed_in_bonus": 75.0,  # unconfirmed cap per contract year (#4019)
    }


_SOURCED_CONFIRMED = {
    ("frank-energie", 2027): {"feed_in_markup", "purchase_markup", "fixed_monthly"},
    ("zonneplan", 2027): {
        "feed_in_markup",
        "feed_in_bonus",
        "purchase_markup",
        "feed_in_fee_per_kwh",
    },
    ("tibber", 2026): {"feed_in_fee_per_kwh"},
    ("tibber", 2027): set(),
    ("anwb-energie", 2026): set(),
    ("anwb-energie", 2027): {"feed_in_fee_per_kwh"},
    ("nextenergy", 2026): set(),
    ("nextenergy", 2027): {"feed_in_fee_per_kwh", "feed_in_markup"},
}


@pytest.mark.parametrize(("supplier", "year"), sorted(_SOURCED_CONFIRMED))
def test_bundled_confirmed_components_are_exactly_the_sourced_ones(supplier, year):
    profile = profile_at(load_bundled(), supplier, "dynamic", date(year, 12, 12))
    assert profile is not None
    assert {c.kind for c in profile.components if c.confirmed} == (
        _SOURCED_CONFIRMED[(supplier, year)]
    )


@pytest.mark.parametrize(
    ("supplier", "year", "kind", "value"),
    [
        ("nextenergy", 2026, "purchase_markup", 0.021),
        ("tibber", 2027, "purchase_markup", 0.018),
        ("tibber", 2027, "fixed_monthly", 6.99),
        ("anwb-energie", 2027, "purchase_markup", 0.017),
    ],
)
def test_bundled_over_confirmed_terms_are_assumed_with_unchanged_value(
    supplier, year, kind, value
):
    profile = profile_at(load_bundled(), supplier, "dynamic", date(year, 12, 12))
    comp = {c.kind: c for c in profile.components}[kind]
    assert (comp.value, comp.confirmed, comp.status) == (value, False, "assumed")
    assert comp.note


def test_bundled_data_version_is_twenty_three():
    assert load_bundled().data_version == 23


@pytest.mark.parametrize("with_status", [False, True])
@pytest.mark.parametrize("missing", ["source_url", "source_date"])
def test_confirmed_component_requires_both_source_fields(missing, with_status):
    fields = {"source_url": _URL, "source_date": "2026-11-01"}
    fields[missing] = None
    if with_status:
        fields["status"] = "confirmed"
    with pytest.raises(ValueError, match=f"{missing} is required"):
        load_registry(_with_comps(_comp(**fields)))


def test_bundled_frank_2027_floor_has_source_fields():
    from custom_components.alpha_ems_manager.ems.tariffs.registry import profile_at

    profile = profile_at(load_bundled(), "frank-energie", "dynamic", date(2027, 1, 1))
    floor = next(c for c in profile.components if c.kind == "feed_in_markup")
    assert floor.confirmed
    assert floor.source_url and floor.source_url.startswith("https://")
    assert floor.source_date is not None


def test_bundled_frank_2027_has_no_purchase_markup_block_reason():
    from custom_components.alpha_ems_manager.ems.tariffs import (
        TariffOptions,
        assess_tariffs,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.registry import profile_at
    from custom_components.alpha_ems_manager.ems.tariffs.terms import Resolution

    day = date(2027, 3, 1)
    profile = profile_at(load_bundled(), "frank-energie", "dynamic", day)
    opts = TariffOptions(rules_from=date(2027, 1, 1), energy_tax_eur_kwh=0.12)
    reasons = assess_tariffs(opts, Resolution(profile, False, ()), day).reasons
    assert "unconfirmed_supplier_profile:purchase_markup" not in reasons
    fixed = next(c for c in profile.components if c.kind == "fixed_monthly")
    assert "non-blocking" in fixed.note


def test_bundled_2027_statutory_rule_is_confirmed_by_the_ministry_document():
    # #3390: both figures are shown by the Ministry of Finance document.
    reg = load_bundled()
    rule = next(r for r in reg.statutory_rules if r.year == 2027)
    assert rule.status == "confirmed"
    assert rule.source_url.startswith("https://open.overheid.nl/")
    assert str(rule.source_date) == "2026-12-21"
    assert "statute text itself (wetten.overheid.nl) was not read" in rule.note


# --- quoted-value check for confirming a statutory year ---------------------


def _stat_doc(**over) -> dict:
    doc = _doc()
    rule = {
        "year": 2027,
        "valid_from": "2027-01-01",
        "energy_tax_eur_kwh": 0.088,
        "tax_reduction_eur_year": 519.58,
        "status": "confirmed",
        "source_url": "https://example.invalid/staatsblad",
        "source_date": "2026-12-20",
        "source_quote": "De tarieven bedragen 0,088 euro per kWh.",
    }
    rule.update(over)
    rule = {k: v for k, v in rule.items() if v is not _DROP}
    doc["statutory_rules"] = [rule]
    return doc


_DROP = object()


@pytest.mark.parametrize("field", ["source_url", "source_date", "source_quote"])
def test_confirmed_statutory_rule_requires_source_fields(field):
    with pytest.raises(ValueError, match=field):
        load_registry(_stat_doc(**{field: _DROP}))


def test_confirmed_statutory_rule_requires_https_source_url():
    with pytest.raises(ValueError, match="source_url"):
        load_registry(_stat_doc(source_url="http://example.invalid/x"))


@pytest.mark.parametrize(
    "quote",
    [
        "De tarieven bedragen 0,088 euro per kWh.",
        "Energy tax is 0.088 EUR/kWh excl. VAT.",
    ],
)
def test_confirmed_statutory_rule_with_matching_quote_is_accepted(quote):
    reg = load_registry(_stat_doc(source_quote=quote))
    rule = reg.statutory_rules[0]
    assert rule.status == "confirmed"
    assert rule.source_quote == quote


@pytest.mark.parametrize(
    "quote",
    ["De tarieven bedragen 0,089 euro per kWh.", "Rate 10,0880 and 1,088", "no rate"],
)
def test_confirmed_statutory_rule_with_mismatching_quote_is_rejected(quote):
    with pytest.raises(ValueError, match="source_quote"):
        load_registry(_stat_doc(source_quote=quote))


def test_announced_statutory_rule_needs_no_quote():
    reg = load_registry(_stat_doc(status="announced", source_quote=_DROP))
    assert reg.statutory_rules[0].source_quote is None


def test_bundled_confirmed_2026_rule_still_loads_without_quote():
    rule = next(r for r in load_bundled().statutory_rules if r.year == 2026)
    assert rule.status == "confirmed"
    assert rule.source_quote is None


def test_bundled_2027_energy_tax_is_confirmed_with_value_0_08802_and_quote():
    rule = next(r for r in load_bundled().statutory_rules if r.year == 2027)
    assert rule.status == "confirmed"
    assert rule.energy_tax_eur_kwh == 0.08802
    assert rule.tax_reduction_eur_year == 519.58
    assert "0,08802" in rule.source_quote


# --- optional contract type, price source and per-component status ---------

_URL = "https://example.invalid/proof"


def _comp(**over) -> dict:
    comp = {
        "kind": "purchase_markup",
        "value": 0.02,
        "unit": "eur_per_kwh",
        "incl_vat": True,
        "condition": None,
        "confirmed": True,
        "source_url": _URL,
        "source_date": "2026-11-01",
        "note": None,
    }
    comp.update(over)
    return comp


def _with_comps(*comps: dict, **profile_over) -> dict:
    doc = _doc()
    doc["profiles"] = doc["profiles"][:1]
    doc["profiles"][0]["components"] = list(comps)
    doc["profiles"][0].update(profile_over)
    return doc


def test_schema_version_stays_one_and_legacy_document_gets_defaults():
    from custom_components.alpha_ems_manager.ems.tariffs import registry

    assert registry.SCHEMA_VERSION == 1
    reg = load_registry(_doc())
    for profile in reg.profiles:
        assert profile.contract_type == "dynamic"
        assert profile.price_source is None
    first = reg.profiles[0].components
    assert first[0].status == "confirmed"  # confirmed: true, no status key
    assert first[1].status == "assumed"  # confirmed: false, no status key
    assert first[1].source_url is None and first[1].source_date is None


def test_new_optional_keys_load_with_the_unchanged_version_check():
    doc = _with_comps(
        _comp(status="confirmed", source_url=_URL, source_date="2026-11-01"),
        _comp(kind="feed_in_fee_per_kwh", confirmed=False, status="assumed"),
        _comp(kind="fixed_monthly", value=None, confirmed=False, status="missing"),
        contract_type="dynamic",
        price_source="day-ahead feed",
    )
    assert doc["schema_version"] == 1
    reg = load_registry(doc)
    profile = reg.profiles[0]
    assert profile.price_source == "day-ahead feed"
    confirmed, assumed, missing = profile.components
    assert (confirmed.source_url, confirmed.source_date) == (_URL, date(2026, 11, 1))
    assert assumed.status == "assumed" and assumed.value == 0.02
    assert missing.status == "missing" and missing.value is None
    assert missing.confirmed is False


def test_fixed_contract_carries_supply_markup_and_fixed_monthly():
    doc = _with_comps(
        _comp(
            kind="purchase_markup",
            value=0.05,
            status="confirmed",
            source_url=_URL,
            source_date="2026-11-01",
        ),
        _comp(
            kind="fixed_monthly",
            value=6.5,
            unit="eur_per_month",
            status="confirmed",
            source_url=_URL,
            source_date="2026-11-01",
        ),
        contract_type="fixed",
    )
    profile = load_registry(doc).profiles[0]
    assert profile.contract_type == "fixed"
    by_kind = {c.kind: c.value for c in profile.components}
    assert by_kind == {"purchase_markup": 0.05, "fixed_monthly": 6.5}


@pytest.mark.parametrize(
    ("comp", "profile_over", "field"),
    [
        (_comp(status="confirmed", source_url=None), {}, "source_url"),
        (_comp(status="confirmed", source_date=None), {}, "source_date"),
        (_comp(status="confirmed", source_url="http://x.invalid/a"), {}, "source_url"),
        (_comp(status="bogus"), {}, "status"),
        (_comp(status="missing"), {}, "status"),  # contradicts confirmed: true
        (_comp(confirmed=False, status="confirmed"), {}, "status"),
        (_comp(confirmed=False, status="assumed", value=None), {}, "value"),
        (_comp(), {"contract_type": "variable"}, "contract_type"),
        (_comp(), {"price_source": 5}, "price_source"),
    ],
)
def test_invalid_new_fields_are_rejected_naming_the_field(comp, profile_over, field):
    with pytest.raises(ValueError, match=field):
        load_registry(_with_comps(comp, **profile_over))


def test_loader_tolerates_unknown_extra_keys_for_older_integrations():
    doc = _with_comps(_comp(future_key=1), future_profile_key="x")
    doc["future_top_key"] = True
    assert load_registry(doc).profiles[0].components[0].value == 0.02


def test_missing_component_is_not_read_as_zero_by_the_calculator():
    from custom_components.alpha_ems_manager.ems.tariffs import calculator

    profile = load_registry(
        _with_comps(
            _comp(value=None, confirmed=False, status="missing"),
        )
    ).profiles[0]
    assert calculator._sum(profile, "purchase_markup", confirmed_only=False) == 0.0
    assert calculator._sum(profile, "purchase_markup") == 0.0


def test_every_component_kind_has_a_direction():
    assert set(KIND_DIRECTION) == COMPONENT_KINDS
    assert {direction_of(k) for k in COMPONENT_KINDS} <= {
        "compensation",
        "cost",
        "conditional_bonus",
        "supplier_cost",
        "fixed_cost",
    }


def test_direction_and_feed_in_sign_of_the_feed_in_kinds():
    assert direction_of("feed_in_markup") == "compensation"
    assert direction_of("feed_in_fee_per_kwh") == "cost"
    assert direction_of("feed_in_bonus") == "conditional_bonus"
    assert feed_in_sign("feed_in_markup") == 1
    assert feed_in_sign("feed_in_bonus") == 1
    assert feed_in_sign("feed_in_fee_per_kwh") == -1
    assert feed_in_sign("purchase_markup") == 0
    assert feed_in_sign("fixed_monthly") == 0


def test_same_kind_with_different_conditions_is_allowed():
    def add(d):
        comp = dict(d["profiles"][0]["components"][0])
        comp["condition"] = "other"
        d["profiles"][0]["components"].append(comp)

    load_registry(_mut(add))


def test_bundled_frank_2027_lists_missing_terms_never_as_zero():
    reg = load_bundled()
    profile = profile_at(reg, "frank-energie", "dynamic", date(2027, 6, 1))
    kinds = {c.kind: c for c in profile.components}
    assert set(kinds) == {
        "feed_in_markup",
        "purchase_markup",
        "fixed_monthly",
        "feed_in_bonus",  # unconfirmed (#4698)
    }
    assert kinds["purchase_markup"].status == "confirmed"
    assert kinds["fixed_monthly"].status == "confirmed"
    assert kinds["fixed_monthly"].value == 7.25
    assert kinds["fixed_monthly"].confirmed is True
    assert "left out" not in kinds["feed_in_markup"].note
    # the 2026 profile is a different version and keeps its values
    p26 = profile_at(reg, "frank-energie", "dynamic", date(2026, 6, 1))
    assert {c.kind: c for c in p26.components}["fixed_monthly"].value == 7.25


def _rate(**over):
    base = {
        "kind": "energy_tax",
        "value": 0.05,
        "valid_from": "2026-01-01",
        "valid_to": "2027-01-01",
        "source_url": "https://example.invalid/rates",
        "retrieved_at": "2026-12-01",
        "status": "confirmed",
    }
    base.update(over)
    return base


def _v2(*rates):
    doc = _doc()
    doc["schema_version"] = 2
    doc["legal_rates"] = list(rates)
    return doc


def test_schema_1_without_section_loads_with_no_legal_rates():
    reg = load_registry(_doc())
    assert reg.schema_version == 1
    assert reg.legal_rates == ()


def test_schema_2_without_section_loads():
    doc = _doc()
    doc["schema_version"] = 2
    assert load_registry(doc).legal_rates == ()


def test_schema_2_legal_rates_load_into_typed_structure():
    reg = load_registry(
        _v2(
            _rate(),
            _rate(
                value=0.088,
                valid_from="2027-01-01",
                valid_to=None,
                status="announced",
                source_url=None,
                retrieved_at=None,
            ),
            _rate(kind="vat", value=0.21, valid_to=None),
        )
    )
    assert reg.schema_version == 2
    first = reg.legal_rates[0]
    assert isinstance(first, LegalRate)
    assert (first.kind, first.value, first.valid_from) == (
        "energy_tax",
        0.05,
        date(2026, 1, 1),
    )
    assert first.retrieved_at == date(2026, 12, 1)
    assert reg.legal_rates[1].status == "announced"
    assert reg.legal_rates[1].valid_to is None
    with pytest.raises(dataclasses.FrozenInstanceError):
        first.value = 1.0  # type: ignore[misc]


def test_legal_rates_need_schema_2():
    doc = _v2(_rate())
    doc["schema_version"] = 1
    with pytest.raises(ValueError, match="legal_rates needs schema_version"):
        load_registry(doc)


@pytest.mark.parametrize(
    ("rate", "match"),
    [
        (_rate(source_url=None), "source_url"),
        (_rate(retrieved_at=None), "retrieved_at"),
        (_rate(source_url="http://example.invalid/x"), "https"),
        (_rate(kind="gas_tax"), "kind"),
        (_rate(status="draft"), "status"),
        (_rate(value=-0.01), "negative"),
        (_rate(value="0.05"), "value"),
        (_rate(valid_from="2026-13-01"), "valid_from"),
        (_rate(valid_to="2025-01-01"), "valid_to"),
    ],
)
def test_invalid_legal_rate_is_rejected(rate, match):
    with pytest.raises(ValueError, match=match):
        load_registry(_v2(rate))


def test_announced_rate_may_omit_source_and_retrieval_date():
    reg = load_registry(
        _v2(_rate(status="announced", source_url=None, retrieved_at=None))
    )
    assert reg.legal_rates[0].source_url is None


def test_overlapping_legal_rates_of_one_kind_are_rejected():
    with pytest.raises(ValueError, match="legal_rates validity windows overlap"):
        load_registry(_v2(_rate(), _rate(valid_from="2026-06-01", valid_to=None)))


def test_open_ended_legal_rate_followed_by_another_overlaps():
    with pytest.raises(ValueError, match="overlap"):
        load_registry(
            _v2(
                _rate(valid_to=None),
                _rate(valid_from="2027-01-01", valid_to="2028-01-01"),
            )
        )


def test_adjacent_and_other_kind_legal_rates_do_not_overlap():
    reg = load_registry(
        _v2(
            _rate(),
            _rate(valid_from="2027-01-01", valid_to=None),
            _rate(kind="vat", value=0.21),
        )
    )
    assert len(reg.legal_rates) == 3


def test_legal_rates_must_be_a_list():
    doc = _v2()
    doc["legal_rates"] = "none"
    with pytest.raises(ValueError, match="legal_rates must be a list"):
        load_registry(doc)


def test_shipped_registry_stays_schema_1_without_legal_rates():
    reg = load_bundled()
    assert reg.schema_version == 1
    assert reg.legal_rates == ()


def test_registry_components_have_explicit_status_and_source_when_confirmed():
    import json
    from pathlib import Path

    import custom_components.alpha_ems_manager.ems.tariffs as pkg

    doc = json.loads((Path(pkg.__file__).parent / "data" / "registry.json").read_text())
    for profile in doc["profiles"]:
        if profile["valid_from"] != "2027-01-01":
            continue
        for comp in profile["components"]:
            where = (profile["supplier_id"], profile["valid_from"], comp["kind"])
            assert comp.get("status") in {"confirmed", "assumed", "missing"}, where
            if comp["status"] == "confirmed":
                assert comp["confirmed"] is True, where
                assert str(comp.get("source_url", "")).startswith("https://"), where
                assert comp.get("source_date"), where
            else:
                assert comp["confirmed"] is False, where
            if comp["status"] == "missing":
                assert comp["value"] is None, where


def test_zonneplan_2027_purchase_markup_is_sourced_and_reconfirmed():
    # The confirmed 2027 purchase fee changes the import price, so the
    # profile carries a new version: a confirmation of version 1 no longer
    # covers it and the user is asked again.
    profile = profile_at(load_bundled(), "zonneplan", "dynamic", date(2027, 1, 1))
    assert profile is not None and profile.version == 2
    (comp,) = [c for c in profile.components if c.kind == "purchase_markup"]
    assert (comp.value, comp.incl_vat, comp.status) == (0.02, True, "confirmed")
    assert comp.source_url == "https://www.zonneplan.nl/energie/zonnepanelen"
    assert comp.source_date is not None


def test_2027_unpublished_components_carry_their_source_and_stay_unpriced():
    reg = load_bundled()
    for supplier, kind in (
        ("anwb-energie", "fixed_monthly"),
        ("nextenergy", "purchase_markup"),
        ("nextenergy", "fixed_monthly"),
    ):
        profile = profile_at(reg, supplier, "dynamic", date(2027, 1, 1))
        (comp,) = [c for c in profile.components if c.kind == kind]
        assert comp.status == "missing" and comp.value is None, (supplier, kind)
        assert not comp.confirmed, (supplier, kind)
        assert comp.source_url.startswith("https://"), (supplier, kind)


def test_zonneplan_2027_is_not_auto_confirmed_from_2026():
    # data_version 15 adds a confirmed purchase fee to Zonneplan 2027; the
    # auto-confirm path must not copy the 2026 confirmation onto it.
    from custom_components.alpha_ems_manager.ems.tariffs.update_class import (
        classify_update,
    )

    reg = load_bundled()
    old = profile_at(reg, "zonneplan", "dynamic", date(2026, 6, 1))
    new = profile_at(reg, "zonneplan", "dynamic", date(2027, 1, 1))
    result = classify_update(old, new)
    assert not result.same_terms
    assert "kind_added:purchase_markup" in result.reasons
