"""``tariffs_unconfirmed`` repair issue: raised once, cleared on confirmation."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
    TariffAssessment,
)
from custom_components.alpha_ems_manager.ems_runtime import tariff_notice
from custom_components.alpha_ems_manager.ems_runtime.tariff_notice import (
    ISSUE_ID,
    missing_items,
    sync_tariff_issue,
)

TRANSLATIONS = Path(tariff_notice.__file__).parents[1] / "translations"
UNCONFIRMED = TariffAssessment(
    False, ("missing_energy_tax", "unconfirmed_supplier_profile:fixed_fee")
)


@pytest.fixture
def spies():
    with (
        patch.object(tariff_notice.ir, "async_create_issue") as create,
        patch.object(tariff_notice.ir, "async_delete_issue") as delete,
    ):
        yield create, delete


def _coord(language="en"):
    return SimpleNamespace(
        hass=MagicMock(data={}, config=SimpleNamespace(language=language))
    )


def test_raised_once_and_not_on_every_cycle(spies):
    create, delete = spies
    coord = _coord()
    for _ in range(3):
        sync_tariff_issue(coord, UNCONFIRMED)
    assert create.call_count == 1
    args, kwargs = create.call_args
    assert args[1:] == (DOMAIN, ISSUE_ID)
    assert kwargs["translation_key"] == ISSUE_ID and kwargs["is_fixable"] is False
    delete.assert_not_called()


def test_cleared_when_confirmed_and_not_deleted_twice(spies):
    create, delete = spies
    coord = _coord()
    sync_tariff_issue(coord, UNCONFIRMED)
    sync_tariff_issue(coord, TariffAssessment(True))
    sync_tariff_issue(coord, TariffAssessment(True))
    assert create.call_count == 1 and delete.call_count == 1


def test_changed_missing_items_update_the_issue(spies):
    create, _ = spies
    coord = _coord()
    sync_tariff_issue(coord, UNCONFIRMED)
    sync_tariff_issue(coord, TariffAssessment(False, ("missing_vat",)))
    assert create.call_count == 2


def test_no_assessment_counts_as_unconfirmed(spies):
    create, _ = spies
    sync_tariff_issue(_coord(), None)
    assert create.call_count == 1


def test_a_coordinator_without_hass_is_a_noop(spies):
    create, delete = spies
    sync_tariff_issue(SimpleNamespace(), UNCONFIRMED)
    create.assert_not_called()
    delete.assert_not_called()


@pytest.mark.parametrize("language", ["en", "nl"])
def test_missing_items_are_named_without_amounts(spies, language):
    create, _ = spies
    sync_tariff_issue(_coord(language), UNCONFIRMED)
    text = create.call_args.kwargs["translation_placeholders"]["missing"]
    assert not re.search(r"\d", text)
    assert text.count(",") == 1
    assert text == missing_items(UNCONFIRMED.reasons, language)


def test_names_differ_per_language():
    assert missing_items(("missing_vat",), "nl") == "btw"
    assert missing_items(("missing_vat",), "en") == "VAT"


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_translations_exist_with_the_placeholder(lang):
    doc = json.loads((TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"))
    issue = doc["issues"][ISSUE_ID]
    assert "fix_flow" not in issue
    assert issue["title"] and "{missing}" in issue["description"]
    assert not re.search(r"\d", issue["description"].replace("{missing}", ""))
    assert "published" in issue["description"] or "gepubliceerd" in issue["description"]
    assert doc["entity"]["sensor"]["ng_decision_reason"]["state"][
        "blocked_unconfirmed_tariffs"
    ]


# --- confirming single components (#1299) ----------------------------------


def _frank(terms, components=(), overrides=()):
    from datetime import date

    from custom_components.alpha_ems_manager.ems.tariffs.registry import (
        load_bundled,
        profile_at,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.terms import resolve

    reg = load_bundled()
    ver = profile_at(reg, "frank-energie", "dynamic", date(2026, 6, 1)).version
    from custom_components.alpha_ems_manager.ems.tariffs.terms import (
        ProfileConfirmation,
    )

    profile = profile_at(reg, "frank-energie", "dynamic", date(2026, 6, 1))
    terms = terms.with_overrides(profile, overrides).with_confirmation(
        profile,
        ProfileConfirmation(ver, profile.valid_from, frozenset(components)),
    )
    return resolve(
        reg,
        terms,
        "frank-energie",
        "dynamic",
        date(2026, 6, 1),
    )


def test_a_component_counts_only_after_confirm_or_amount():
    from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
        assess_tariffs,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.terms import (
        UserTerms,
        unconfirmed_kinds,
    )

    # the conditional feed_in_bonus is dropped until its condition is confirmed
    all_open = ("feed_in_markup", "fixed_monthly", "purchase_markup")
    assert unconfirmed_kinds(_frank(UserTerms()).profile) == all_open
    one = _frank(UserTerms(), components={"purchase_markup"})
    assert unconfirmed_kinds(one.profile) == ("feed_in_markup", "fixed_monthly")
    amount = _frank(
        UserTerms(),
        overrides=(("feed_in_markup", 0.01),),
        components={"purchase_markup", "fixed_monthly"},
    )
    assert unconfirmed_kinds(amount.profile) == ()
    # the trading guard stays: any open component keeps the tariffs unconfirmed
    from datetime import date

    ok = assess_tariffs(None, one, date(2026, 6, 1))
    assert "unconfirmed_supplier_profile:feed_in_markup" in ok.reasons
    assert "unconfirmed_supplier_profile:purchase_markup" not in ok.reasons


def test_confirmed_components_round_trip_and_reject_bad_input():
    from datetime import date

    from custom_components.alpha_ems_manager.ems.tariffs.terms import (
        ProfileConfirmation,
        UserTerms,
    )

    conf = ProfileConfirmation(1, date(2026, 1, 1), frozenset({"purchase_markup"}))
    terms = UserTerms(confirmations=(conf,))
    assert UserTerms.from_dict(terms.to_dict()) == terms
    assert UserTerms.from_dict({}).confirmations == ()
    for bad in ("purchase_markup", [1], ["no_such_kind"]):
        raw = {"version": 1, "valid_from": "2026-01-01", "components": bad}
        with pytest.raises(ValueError, match="components"):
            UserTerms.from_dict({"confirmations": [raw]})


def test_missing_frank_2027_terms_raise_and_confirming_clears(spies):
    from datetime import date

    from custom_components.alpha_ems_manager.ems.tariffs import (
        TariffOptions,
        assess_tariffs,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.registry import (
        load_bundled,
        profile_at,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.terms import Resolution

    create, delete = spies
    day = date(2027, 3, 1)
    profile = profile_at(load_bundled(), "frank-energie", "dynamic", day)
    opts = TariffOptions(rules_from=date(2027, 1, 1), energy_tax_eur_kwh=0.12)
    coord = _coord("en")
    sync_tariff_issue(coord, assess_tariffs(opts, Resolution(profile, False, ()), day))
    blocking = [c for c in create.call_args_list if c.args[2] == tariff_notice.ISSUE_ID]
    assert len(blocking) == 1
    missing = blocking[0].kwargs["translation_placeholders"]["missing"]
    assert "purchase markup" in missing and "fixed monthly" not in missing
    notice = [c for c in create.call_args_list if c.args[2] != tariff_notice.ISSUE_ID]
    assert "fixed monthly" in notice[0].kwargs["translation_placeholders"]["missing"]
    # every component confirmed: the issue is cleared
    from dataclasses import replace

    ok = replace(
        profile,
        components=tuple(
            replace(c, confirmed=True, value=c.value if c.value is not None else 0.01)
            for c in profile.components
        ),
    )
    sync_tariff_issue(coord, assess_tariffs(opts, Resolution(ok, False, ()), day))
    assert {c.args[2] for c in delete.call_args_list} == {
        tariff_notice.ISSUE_ID,
        tariff_notice.NOTICE_ISSUE_ID,
    }


def test_non_blocking_notice_raises_its_own_issue_while_confirmed(spies):
    create, delete = spies
    coord = _coord()
    ok = TariffAssessment(True, (), ("unconfirmed_supplier_profile:fixed_monthly",))
    sync_tariff_issue(coord, ok)
    sync_tariff_issue(coord, ok)
    notice = [
        c for c in create.call_args_list if c.args[2] == "tariffs_unconfirmed_notice"
    ]
    assert len(notice) == 1
    assert "fixed monthly" in notice[0].kwargs["translation_placeholders"]["missing"]
    assert all(c.args[2] != tariff_notice.ISSUE_ID for c in create.call_args_list)
    sync_tariff_issue(coord, TariffAssessment(True))
    assert any(c.args[2] == "tariffs_unconfirmed_notice" for c in delete.call_args_list)


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_notice_translation_exists(lang):
    path = Path(tariff_notice.__file__).parents[1] / "translations" / f"{lang}.json"
    issue = json.loads(path.read_text())["issues"]["tariffs_unconfirmed_notice"]
    assert "{missing}" in issue["description"] and issue["title"]


def test_profile_terms_flag_non_blocking_unconfirmed_amounts():
    from datetime import date

    from custom_components.alpha_ems_manager.ems.tariffs.registry import (
        load_bundled,
        profile_at,
    )
    from custom_components.alpha_ems_manager.ems_runtime.registry_notice import (
        profile_terms_excl_vat,
    )

    profile = profile_at(load_bundled(), "frank-energie", "dynamic", date(2027, 3, 1))
    terms = profile_terms_excl_vat(profile)
    assert "fixed_monthly" in terms.unconfirmed_non_blocking
    assert "purchase_markup" not in terms.unconfirmed_non_blocking
    assert "purchase_markup" in terms.unconfirmed


def _fixable_coord(entry_id="e1"):
    coord = _coord()
    coord.entry = SimpleNamespace(entry_id=entry_id)
    return coord


@pytest.mark.parametrize(
    ("reasons", "fixable"),
    [
        (("unconfirmed_supplier_profile",), True),
        (
            ("unconfirmed_supplier_profile:fixed_fee", "unconfirmed_supplier_profile"),
            True,
        ),
        (("unconfirmed_supplier_profile", "missing_vat"), False),
        (("no_tariff_options",), False),
        (("x_unconfirmed_supplier_profile",), False),
        (("unconfirmed_supplier_profilex",), False),
        ((), False),
    ],
)
def test_fixable_only_when_all_reasons_are_supplier_reasons(spies, reasons, fixable):
    create, _ = spies
    sync_tariff_issue(_fixable_coord(), TariffAssessment(False, reasons))
    kwargs = create.call_args.kwargs
    assert kwargs["is_fixable"] is fixable
    if fixable:
        assert kwargs["data"]["entry_id"] == "e1" and kwargs["data"]["missing"]
    else:
        assert kwargs.get("data") is None
    expected_key = tariff_notice.FIXABLE_TRANSLATION_KEY if fixable else ISSUE_ID
    assert kwargs["translation_key"] == expected_key


def test_no_assessment_or_no_entry_id_is_not_fixable(spies):
    create, _ = spies
    sync_tariff_issue(_fixable_coord(), None)
    assert create.call_args.kwargs["is_fixable"] is False
    supplier = TariffAssessment(False, ("unconfirmed_supplier_profile",))
    sync_tariff_issue(_coord(), supplier)  # no entry attribute at all
    assert create.call_args.kwargs["is_fixable"] is False


def test_fixability_or_entry_change_recreates_and_same_state_does_not(spies):
    create, _ = spies
    supplier = TariffAssessment(False, ("unconfirmed_supplier_profile",))
    coord = _fixable_coord("e1")
    sync_tariff_issue(coord, supplier)
    sync_tariff_issue(coord, supplier)
    assert create.call_count == 1
    # a second entry syncing: the most recent sync wins on the single issue
    other = _fixable_coord("e2")
    other.hass = coord.hass
    sync_tariff_issue(other, supplier)
    assert create.call_count == 2
    assert create.call_args.kwargs["data"]["entry_id"] == "e2"
    assert {c.args[2] for c in create.call_args_list} == {ISSUE_ID}
    # another reason joins: no longer fixable, re-created
    sync_tariff_issue(
        other, TariffAssessment(False, ("unconfirmed_supplier_profile", "missing_vat"))
    )
    assert create.call_count == 3
    assert create.call_args.kwargs["is_fixable"] is False


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_tariffs_unconfirmed_has_a_fix_flow_translation(lang):
    data = json.loads((TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"))
    flow = data["issues"][tariff_notice.FIXABLE_TRANSLATION_KEY]["fix_flow"]
    assert "confirm_profile" in flow["step"]["confirm"]["data"]
    assert "no_profile" in flow["abort"]


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_no_issue_translation_mixes_a_description_with_a_fix_flow(lang):
    """Hassfest allows either a description or a fix flow per issue key."""
    doc = json.loads((TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"))
    issues = doc["issues"]
    assert not [k for k, v in issues.items() if "fix_flow" in v and "description" in v]
    assert "fix_flow" in issues[tariff_notice.FIXABLE_TRANSLATION_KEY]


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_fix_flow_texts_use_only_placeholders_the_flow_provides(lang):
    from custom_components.alpha_ems_manager.repairs import NOTICE_PLACEHOLDER_KEYS

    allowed = set(NOTICE_PLACEHOLDER_KEYS) | {
        "supplier",
        "version",
        "components",
        "source_url",
        "source_date",
    }
    doc = json.loads((TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"))
    for key in ("supplier_profile", "supplier_profile_unconfirmed"):
        text = doc["issues"][key]["fix_flow"]["step"]["confirm"]["description"]
        assert set(re.findall(r"\{(\w+)\}", text)) <= allowed
    text = doc["issues"][tariff_notice.FIXABLE_TRANSLATION_KEY]["fix_flow"]["step"][
        "confirm"
    ]["description"]
    assert "{missing}" in text and set(re.findall(r"\{(\w+)\}", text)) <= allowed
