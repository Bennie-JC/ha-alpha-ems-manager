"""Tests for the daily next-year tariff status check (invented data only)."""

from __future__ import annotations

import ast
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.diagnostics import (
    _tariff_status_check_all_block,
    _tariff_status_check_block,
)
from custom_components.alpha_ems_manager.ems.tariffs import registry as reg_mod
from custom_components.alpha_ems_manager.ems.tariffs import status_check
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    load_bundled,
    load_registry,
)
from custom_components.alpha_ems_manager.ems.tariffs.rules import DUTCH_RULES, RuleSet
from custom_components.alpha_ems_manager.ems.tariffs.status_check import (
    check_all_suppliers,
    check_next_year,
)
from custom_components.alpha_ems_manager.ems.tariffs.terms import (
    ProfileConfirmation,
    UserTerms,
)
from custom_components.alpha_ems_manager.ems.tariffs.timeline import ProfileTimeline

AMS = ZoneInfo("Europe/Amsterdam")
BUNDLED = load_bundled()
CATALOGUE = sorted({(p.supplier_id, p.contract_id) for p in BUNDLED.profiles})


def _comp(kind, value, confirmed=True):
    confirmed = confirmed and value is not None
    return {
        "kind": kind,
        "value": value,
        "unit": "eur_per_kwh",
        "incl_vat": True,
        "condition": None,
        "confirmed": confirmed,
        "source_url": "https://example.invalid/proof",
        "source_date": "2026-11-01",
        "note": None,
        **({"status": "missing"} if value is None else {}),
    }


def _registry(year: int, components):
    data = {
        "schema_version": 1,
        "data_version": 1,
        "generated_at": "2026-12-01T00:00:00+00:00",
        "profiles": [
            {
                "supplier_id": "s",
                "contract_id": "c",
                "valid_from": f"{year}-01-01",
                "valid_to": f"{year}-12-31",
                "version": 1,
                "source": {
                    "url": "https://example.invalid/t",
                    "retrieved_at": "2026-11-30",
                    "doc_date": None,
                },
                "resolution": "quarter",
                "battery_double_tax": "unknown",
                "components": components,
            }
        ],
    }
    return load_registry(data)


def _timeline(registry, supplier="s", contract="c"):
    return ProfileTimeline.build(registry, UserTerms(), supplier, contract, AMS)


@pytest.mark.parametrize(("supplier", "contract"), CATALOGUE)
def test_every_catalogue_supplier_lists_missing_and_unconfirmed_kinds(
    supplier, contract
):
    timeline = _timeline(BUNDLED, supplier, contract)
    result = check_next_year(timeline, DUTCH_RULES, date(2026, 12, 31))
    assert result.year == 2027
    assert result.supplier_id == supplier
    assert result.profile_status == "ready"
    prof = timeline.at_local_date(date(2027, 1, 1))
    prof = prof.pending or prof.profile
    expected_missing = {
        c.kind for c in prof.components if c.value is None or c.status == "missing"
    }
    expected_unconfirmed = {
        c.kind
        for c in prof.components
        if c.kind not in expected_missing and not c.confirmed
    }
    assert set(result.missing_kinds) == expected_missing
    assert expected_unconfirmed <= set(result.unconfirmed_kinds)
    assert not set(result.unconfirmed_kinds) & expected_missing
    assert result.missing_kinds == tuple(sorted(result.missing_kinds))


def test_missing_unconfirmed_and_ready_are_told_apart():
    full = _registry(2027, [_comp("purchase_markup", 0.01)])
    ready = check_next_year(_timeline(full), DUTCH_RULES, date(2026, 6, 1))
    assert ready.missing_kinds == () and ready.unconfirmed_kinds == ()
    gaps = _registry(
        2027,
        [
            _comp("purchase_markup", 0.01, confirmed=False),
            _comp("feed_in_fee_fixed_month", None),
        ],
    )
    result = check_next_year(_timeline(gaps), DUTCH_RULES, date(2026, 6, 1))
    assert result.missing_kinds == ("feed_in_fee_fixed_month",)
    assert result.unconfirmed_kinds == ("purchase_markup",)
    assert result.next_year_ready is False


def _bonus_registry():
    bonus = _comp("feed_in_bonus", 0.01)
    bonus["condition"] = "slim"
    return _registry(2027, [_comp("purchase_markup", 0.01, confirmed=False), bonus])


def _bonus_timeline(conditions):
    terms = UserTerms(
        confirmations=(
            ProfileConfirmation(
                1, date(2027, 1, 1), frozenset({"purchase_markup"}), conditions
            ),
        )
    )
    return ProfileTimeline.build(_bonus_registry(), terms, "s", "c", AMS)


def test_condition_pending_kinds_name_only_condition_caused_kinds():
    today = date(2026, 6, 1)
    # The profile is not confirmed by the user yet, so it is the pending one.
    plain = check_next_year(_timeline(_bonus_registry()), DUTCH_RULES, today)
    assert plain.unconfirmed_kinds == ("feed_in_bonus", "purchase_markup")
    assert plain.condition_pending_kinds == ("feed_in_bonus",)
    assert set(plain.condition_pending_kinds) <= set(plain.unconfirmed_kinds)
    assert plain.next_year_ready is False


def test_confirming_the_condition_clears_both_lists():
    done = check_next_year(
        _bonus_timeline(frozenset({"slim"})), DUTCH_RULES, date(2026, 6, 1)
    )
    assert done.unconfirmed_kinds == () and done.condition_pending_kinds == ()


def test_all_suppliers_row_carries_condition_pending_kinds():
    rows = check_all_suppliers(_bonus_registry(), DUTCH_RULES, date(2026, 6, 1))
    assert rows[0].condition_pending_kinds == ("feed_in_bonus",)
    assert set(rows[0].condition_pending_kinds) <= set(rows[0].unconfirmed_kinds)
    assert rows[0].as_dict()["condition_pending_kinds"] == ["feed_in_bonus"]


def test_ready_needs_a_confirmed_profile_and_confirmed_statutory_fields():
    full = _registry(2027, [_comp("purchase_markup", 0.01)])
    result = check_next_year(_timeline(full), DUTCH_RULES, date(2026, 6, 1))
    statutory_ok = all(
        s in ("confirmed", "override") for _, s in result.statutory_status
    )
    assert result.next_year_ready is statutory_ok
    assert dict(result.statutory_status).keys() >= {"energy_tax_eur_kwh", "vat"}


def test_no_profile_and_no_supplier_are_not_ready():
    only_2027 = _registry(2027, [_comp("purchase_markup", 0.01)])
    # On 2027-01-01 the check evaluates 2028: no profile there.
    result = check_next_year(_timeline(only_2027), DUTCH_RULES, date(2027, 1, 1))
    assert result.profile_status == "no_profile"
    assert result.next_year_ready is False
    empty = check_next_year(ProfileTimeline.empty(AMS), DUTCH_RULES, date(2026, 6, 1))
    assert empty.profile_status == "no_supplier"
    assert empty.next_year_ready is False
    assert empty.missing_kinds == ()


def test_year_rule_across_the_new_year_boundary():
    registry = _registry(2027, [_comp("purchase_markup", 0.01)])
    timeline = _timeline(registry)
    before = datetime(2026, 12, 31, 23, 30, tzinfo=AMS).date()
    after = datetime(2027, 1, 1, 0, 30, tzinfo=AMS).date()
    assert check_next_year(timeline, DUTCH_RULES, before).year == 2027
    assert check_next_year(timeline, DUTCH_RULES, before).profile_status == "ready"
    assert check_next_year(timeline, DUTCH_RULES, after).year == 2028
    assert check_next_year(timeline, DUTCH_RULES, after).profile_status == "no_profile"


def test_result_is_frozen_and_dict_has_the_documented_keys():
    result = check_next_year(
        _timeline(_registry(2027, [_comp("purchase_markup", 0.01)])),
        DUTCH_RULES,
        date(2026, 6, 1),
    )
    with pytest.raises(AttributeError):
        result.year = 1  # type: ignore[misc]
    assert list(result.as_dict()) == [
        "checked_local_date",
        "year",
        "supplier_id",
        "contract_id",
        "profile_status",
        "missing_kinds",
        "unconfirmed_kinds",
        "condition_pending_kinds",
        "statutory_status",
        "next_year_ready",
        "next_year_block_reason",
    ]
    assert result.as_dict()["checked_local_date"] == "2026-06-01"


def test_module_is_pure_and_has_no_notification_or_url():
    tree = ast.parse(Path(status_check.__file__).read_text(encoding="utf-8"))
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
        elif isinstance(node, ast.Import):
            names.extend(a.name for a in node.names)
    assert not any(n.startswith(("homeassistant", "custom_components")) for n in names)
    text = Path(status_check.__file__).read_text(encoding="utf-8")
    assert "http" not in text
    assert "repair" not in text.lower() and "notification" not in text.lower()
    assert reg_mod  # registry import stays the only data source


def _two_supplier_registry(year: int, second_year: int):
    def prof(supplier, valid_year, components):
        return {
            "supplier_id": supplier,
            "contract_id": "c",
            "valid_from": f"{valid_year}-01-01",
            "valid_to": f"{valid_year}-12-31",
            "version": 1,
            "source": {
                "url": "https://example.invalid/t",
                "retrieved_at": "2026-11-30",
                "doc_date": None,
            },
            "resolution": "quarter",
            "battery_double_tax": "unknown",
            "components": components,
        }

    return load_registry(
        {
            "schema_version": 1,
            "data_version": 1,
            "generated_at": "2026-12-01T00:00:00+00:00",
            "profiles": [
                prof("full", year, [_comp("purchase_markup", 0.01)]),
                prof(
                    "gappy",
                    second_year,
                    [
                        _comp("purchase_markup", 0.01, confirmed=False),
                        _comp("feed_in_fee_fixed_month", None),
                    ],
                ),
            ],
        }
    )


def _confirmed_rules(unconfirm_2027: bool = False) -> RuleSet:
    """DUTCH_RULES with every 2027 statutory field confirmed (or announced)."""
    status = "announced" if unconfirm_2027 else "confirmed"
    years = tuple(
        replace(
            y,
            energy_tax_eur_kwh=replace(y.energy_tax_eur_kwh, status=status),
            tax_reduction_eur_year=replace(y.tax_reduction_eur_year, status=status),
        )
        if y.year == 2027
        else y
        for y in DUTCH_RULES.years
    )
    return replace(DUTCH_RULES, years=years)


def test_all_suppliers_ready_and_incomplete_are_told_apart():
    registry = _two_supplier_registry(2027, 2027)
    rules = _confirmed_rules()
    full, gappy = check_all_suppliers(registry, rules, date(2026, 6, 1), UserTerms())
    assert (full.supplier_id, gappy.supplier_id) == ("full", "gappy")
    assert full.contract_id == "c"
    assert full.next_year_ready is True
    assert full.missing_kinds == () and full.unconfirmed_kinds == ()
    assert gappy.next_year_ready is False
    assert gappy.missing_kinds == ("feed_in_fee_fixed_month",)
    assert gappy.unconfirmed_kinds == ("purchase_markup",)
    assert "value" not in str(gappy.as_dict())
    # The active-supplier check agrees on both.
    for name, ready in (("full", True), ("gappy", False)):
        single = check_next_year(_timeline(registry, name), rules, date(2026, 6, 1))
        assert single.next_year_ready is ready


def test_all_suppliers_are_not_ready_while_statutory_fields_are_unconfirmed():
    registry = _two_supplier_registry(2027, 2027)
    rules = _confirmed_rules(unconfirm_2027=True)
    full, _gappy = check_all_suppliers(registry, rules, date(2026, 6, 1), UserTerms())
    assert full.missing_kinds == () and full.unconfirmed_kinds == ()
    assert full.next_year_ready is False


def test_all_suppliers_without_next_year_profile_is_no_profile():
    registry = _two_supplier_registry(2027, 2026)
    full, gappy = check_all_suppliers(
        registry, DUTCH_RULES, date(2026, 6, 1), UserTerms()
    )
    assert gappy.profile_status == "no_profile"
    assert gappy.next_year_ready is False
    assert gappy.missing_kinds == () and gappy.unconfirmed_kinds == ()
    assert full.profile_status == "ready"


def test_all_suppliers_follow_the_year_rule_and_need_local_today():
    registry = _two_supplier_registry(2027, 2027)
    after = check_all_suppliers(registry, DUTCH_RULES, date(2027, 1, 1), UserTerms())
    assert {r.profile_status for r in after} == {"no_profile"}
    assert check_all_suppliers(None, DUTCH_RULES, date(2026, 6, 1)) == ()
    with pytest.raises(ValueError, match="local_today"):
        check_all_suppliers(registry, DUTCH_RULES, None)


@pytest.mark.parametrize(("supplier", "contract"), CATALOGUE)
def test_all_suppliers_match_the_single_check_for_the_bundled_catalogue(
    supplier, contract
):
    today = date(2026, 12, 31)
    rows = check_all_suppliers(BUNDLED, DUTCH_RULES, today, UserTerms())
    assert len(rows) == len(CATALOGUE)
    row = next(
        r for r in rows if (r.supplier_id, r.contract_id) == (supplier, contract)
    )
    single = check_next_year(_timeline(BUNDLED, supplier, contract), DUTCH_RULES, today)
    assert row.profile_status == single.profile_status
    assert row.missing_kinds == single.missing_kinds
    assert row.unconfirmed_kinds == single.unconfirmed_kinds
    assert row.next_year_ready is single.next_year_ready


def test_all_suppliers_diagnostics_block():
    assert _tariff_status_check_all_block(SimpleNamespace()) is None
    rows = check_all_suppliers(
        _two_supplier_registry(2027, 2027), DUTCH_RULES, date(2026, 6, 1), UserTerms()
    )
    block = _tariff_status_check_all_block(
        SimpleNamespace(tariff_status_check_all=rows)
    )
    assert [b["supplier_id"] for b in block] == ["full", "gappy"]
    assert list(block[0]) == [
        "supplier_id",
        "contract_id",
        "profile_status",
        "missing_kinds",
        "unconfirmed_kinds",
        "condition_pending_kinds",
        "next_year_ready",
        "next_year_block_reason",
    ]


# --- coordinator wiring and diagnostics ---


@pytest.fixture
def ams_default_zone():
    from homeassistant.util import dt as dt_util

    previous = dt_util.get_default_time_zone()
    dt_util.set_default_time_zone(AMS)
    yield
    dt_util.set_default_time_zone(previous)


def _fake_coordinator(now_holder):
    from custom_components.alpha_ems_manager import coordinator as mod

    coord = SimpleNamespace(
        config=SimpleNamespace(supplier_id="tibber", contract_id="dynamic"),
        tariff_status_check=None,
        tariff_status_check_all=None,
    )
    run = mod.AlphaEmsCoordinator._run_tariff_status_check
    return coord, lambda now: run(coord, now)


def test_runs_once_per_local_date_and_again_on_the_next(monkeypatch, ams_default_zone):
    from custom_components.alpha_ems_manager import coordinator as mod

    calls = []
    real = mod.check_next_year

    def spy(*args, **kwargs):
        calls.append(args[2])
        return real(*args, **kwargs)

    monkeypatch.setattr(mod, "check_next_year", spy)
    monkeypatch.setattr(
        mod, "resolve_timeline", lambda cfg, tz: ProfileTimeline.empty(tz)
    )
    coord, tick = _fake_coordinator(None)
    tick(datetime(2026, 12, 31, 0, 0, 30, tzinfo=AMS))
    tick(datetime(2026, 12, 31, 23, 59, tzinfo=AMS))
    assert calls == [date(2026, 12, 31)]
    assert coord.tariff_status_check.year == 2027
    tick(datetime(2027, 1, 1, 0, 0, 30, tzinfo=AMS))
    assert calls == [date(2026, 12, 31), date(2027, 1, 1)]
    assert coord.tariff_status_check.year == 2028
    assert coord.tariff_status_check_all is not None


def test_local_date_not_utc_decides_the_day(monkeypatch, ams_default_zone):
    from custom_components.alpha_ems_manager import coordinator as mod

    monkeypatch.setattr(
        mod, "resolve_timeline", lambda cfg, tz: ProfileTimeline.empty(tz)
    )
    coord, tick = _fake_coordinator(None)
    # 23:30 UTC on 31-12 is already 1 January in Amsterdam.
    tick(datetime(2026, 12, 31, 23, 30, tzinfo=ZoneInfo("UTC")))
    assert coord.tariff_status_check.checked_local_date == date(2027, 1, 1)
    assert coord.tariff_status_check.year == 2028


def test_diagnostics_block_is_none_before_the_first_run():
    assert _tariff_status_check_block(SimpleNamespace()) is None
    assert _tariff_status_check_block(SimpleNamespace(tariff_status_check=None)) is None


def test_diagnostics_block_carries_the_listed_fields():
    result = check_next_year(
        _timeline(_registry(2027, [_comp("purchase_markup", 0.01)])),
        DUTCH_RULES,
        date(2026, 6, 1),
    )
    block = _tariff_status_check_block(SimpleNamespace(tariff_status_check=result))
    assert {"checked_local_date", "missing_kinds", "unconfirmed_kinds"} <= set(block)
    assert {"statutory_status", "next_year_ready"} <= set(block)


def mod_path():
    from custom_components.alpha_ems_manager import coordinator as mod

    return mod.__file__


def test_frank_2027_is_not_ready_while_the_monthly_fee_is_unpublished():
    timeline = _timeline(BUNDLED, "frank-energie", "dynamic")
    result = check_next_year(timeline, DUTCH_RULES, date(2026, 12, 31))
    prof = timeline.at_local_date(date(2027, 1, 1))
    comps = {c.kind: c for c in (prof.pending or prof.profile).components}
    primary_ok = all(
        comps[k].confirmed and comps[k].value is not None
        for k in ("purchase_markup", "fixed_monthly")
    )
    if primary_ok:
        assert "purchase_markup" not in result.missing_kinds
        return
    # Unpublished: never read as 0, listed as missing, not ready.
    assert comps["purchase_markup"].confirmed
    assert comps["purchase_markup"].value == 0.01815
    assert "purchase_markup" not in result.missing_kinds
    assert comps["fixed_monthly"].value is None
    assert not comps["fixed_monthly"].confirmed
    assert "fixed_monthly" in result.missing_kinds
    assert result.next_year_ready is False


def test_frank_2027_values_never_copy_2026_unless_confirmed_from_source():
    profiles = {
        p.valid_from.year: {c.kind: c for c in p.components}
        for p in BUNDLED.profiles
        if p.supplier_id == "frank-energie" and p.contract_id == "dynamic"
    }
    for kind in ("purchase_markup", "fixed_monthly"):
        new, old = profiles[2027][kind], profiles[2026][kind]
        if new.value is not None and new.value == old.value:
            assert new.confirmed and new.source_url and new.source_date


# --- next_year_ready includes the profile confirmation (#3435) ---------------


def _unconfirmed_profile_registry():
    # Every blocking kind carries a confirmed value but the unconfirmed
    # decision-relevant kind keeps the catalogue from confirming the profile.
    return _registry(2027, [_comp("purchase_markup", 0.01, confirmed=False)])


def _checks(registry, terms=None, supplier="s"):
    terms = terms or UserTerms()
    timeline = ProfileTimeline.build(registry, terms, supplier, "c", AMS)
    today = date(2026, 12, 31)
    single = check_next_year(timeline, _confirmed_rules(), today)
    (entry,) = [
        e
        for e in check_all_suppliers(registry, _confirmed_rules(), today, terms)
        if e.supplier_id == supplier
    ]
    return single, entry


def test_unconfirmed_profile_is_not_ready_with_profile_reason():
    # No decision-relevant kind: the catalogue cannot confirm the profile.
    single, entry = _checks(_registry(2027, [_comp("feed_in_fee_fixed_month", 0.5)]))
    assert single.next_year_ready is entry.next_year_ready is False
    assert single.next_year_block_reason == "profile_unconfirmed"
    assert entry.next_year_block_reason == "profile_unconfirmed"
    assert single.missing_kinds == () and single.unconfirmed_kinds == ()


def test_user_confirmed_profile_is_ready_with_reason_none():
    registry = _unconfirmed_profile_registry()
    terms = UserTerms(
        confirmations=(
            ProfileConfirmation(
                1, date(2027, 1, 1), frozenset({"purchase_markup"}), frozenset()
            ),
        )
    )
    single, entry = _checks(registry, terms)
    assert single.next_year_ready is entry.next_year_ready is True
    assert single.next_year_block_reason == entry.next_year_block_reason == "none"


def test_catalogue_confirmed_profile_is_ready_with_reason_none():
    registry = _registry(2027, [_comp("purchase_markup", 0.01)])
    single, entry = _checks(registry)
    assert single.next_year_ready is entry.next_year_ready is True
    assert single.next_year_block_reason == entry.next_year_block_reason == "none"


def test_missing_kind_gives_kind_missing():
    registry = _registry(2027, [_comp("purchase_markup", None)])
    single, entry = _checks(registry)
    assert single.next_year_ready is entry.next_year_ready is False
    assert single.next_year_block_reason == entry.next_year_block_reason
    assert single.next_year_block_reason == "kind_missing"


def test_unconfirmed_kind_gives_kind_unconfirmed():
    single, entry = _checks(_unconfirmed_profile_registry())
    assert single.next_year_ready is entry.next_year_ready is False
    assert single.unconfirmed_kinds == ("purchase_markup",)
    assert single.next_year_block_reason == entry.next_year_block_reason
    assert single.next_year_block_reason == "kind_unconfirmed"


def test_precedence_missing_over_unconfirmed_over_profile():
    both = _registry(
        2027,
        [
            _comp("purchase_markup", 0.01, confirmed=False),
            _comp("feed_in_markup", None),
        ],
    )
    single, entry = _checks(both)
    assert single.profile_status == "ready"
    assert single.next_year_block_reason == entry.next_year_block_reason
    assert single.next_year_block_reason == "kind_missing"
    assert status_check.block_reason((), ("x",), True) == "kind_unconfirmed"
    assert status_check.block_reason((), (), True) == "profile_unconfirmed"
    assert status_check.block_reason((), (), False) == "none"


def test_positional_construction_keeps_working_with_default_reason():
    check = status_check.TariffStatusCheck(
        date(2026, 12, 30), 2027, "s", "c", "ready", (), (), (), (), True
    )
    assert check.next_year_block_reason == "none"
    assert check.as_dict()["next_year_block_reason"] == "none"
