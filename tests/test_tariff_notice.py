"""Retired tariff repair issues (D-0314): none is raised, leftovers are removed."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
    TariffAssessment,
)
from custom_components.alpha_ems_manager.ems_runtime import tariff_notice
from custom_components.alpha_ems_manager.ems_runtime.tariff_notice import (
    RETIRED_ISSUE_IDS,
    remove_retired_tariff_issues,
)

UNCONFIRMED = TariffAssessment(
    False, ("missing_energy_tax", "unconfirmed_supplier_profile:fixed_fee")
)


def test_the_retired_ids_are_the_tariff_and_supplier_profile_issues():
    assert set(RETIRED_ISSUE_IDS) == {
        "tariffs_unconfirmed",
        "tariffs_unconfirmed_supplier",
        "tariffs_unconfirmed_notice",
        "supplier_profile_unconfirmed",
    }


def test_removal_deletes_each_retired_id_and_creates_nothing():
    with (
        patch.object(tariff_notice.ir, "async_create_issue") as create,
        patch.object(tariff_notice.ir, "async_delete_issue") as delete,
    ):
        remove_retired_tariff_issues(MagicMock())
    create.assert_not_called()
    assert [c.args[1:] for c in delete.call_args_list] == [
        (DOMAIN, issue_id) for issue_id in RETIRED_ISSUE_IDS
    ]


def test_the_module_has_no_issue_creating_entry_point():
    assert not hasattr(tariff_notice, "sync_tariff_issue")
    src = Path(tariff_notice.__file__).read_text(encoding="utf-8")
    assert "async_create_issue" not in src


def test_planning_with_an_unconfirmed_assessment_raises_no_issue():
    """The runner no longer imports or calls the notice sync."""

    from custom_components.alpha_ems_manager import ems_runner

    src = Path(ems_runner.__file__).read_text(encoding="utf-8")
    assert "sync_tariff_issue" not in src
    assert "tariff_notice" not in src
    assert UNCONFIRMED.confirmed is False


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


def test_profile_terms_flag_non_blocking_unconfirmed_amounts():
    from datetime import date

    from custom_components.alpha_ems_manager.ems.tariffs.registry import (
        load_bundled,
        profile_at,
    )
    from custom_components.alpha_ems_manager.ems_runtime.registry_notice import (
        profile_terms_excl_vat,
    )

    # Zonneplan 2027 keeps an assumed (unconfirmed) fixed_monthly; Frank 2027
    # fixed_monthly was confirmed by #3397 and no longer flags.
    profile = profile_at(load_bundled(), "zonneplan", "dynamic", date(2027, 3, 1))
    terms = profile_terms_excl_vat(profile)
    assert "fixed_monthly" in terms.unconfirmed_non_blocking
    assert "purchase_markup" not in terms.unconfirmed
    frank = profile_at(load_bundled(), "frank-energie", "dynamic", date(2027, 3, 1))
    # #4698: only the unconfirmed, non-blocking bonus is listed.
    frank_terms = profile_terms_excl_vat(frank)
    assert frank_terms.unconfirmed == ("feed_in_bonus",)
    assert frank_terms.unconfirmed_non_blocking == ("feed_in_bonus",)


async def test_setup_deletes_leftover_issues_of_the_retired_ids(
    hass, mock_config_entry, source_entities
):
    """AC-2: an upgrade keeps no old repair issue after the setup."""
    from homeassistant.helpers import issue_registry as ir

    for issue_id in RETIRED_ISSUE_IDS:
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=issue_id,
        )
    registry = ir.async_get(hass)
    assert all(registry.async_get_issue(DOMAIN, i) for i in RETIRED_ISSUE_IDS)
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert not any(registry.async_get_issue(DOMAIN, i) for i in RETIRED_ISSUE_IDS)


async def test_the_supplier_confirmation_repair_flow_is_gone(hass):
    """AC-4: only the device-function flow remains; the old ids are unknown."""
    from custom_components.alpha_ems_manager import repairs

    assert not hasattr(repairs, "ConfirmSupplierTermsRepairFlow")
    for issue_id in RETIRED_ISSUE_IDS:
        with pytest.raises(ValueError, match="unknown repair issue"):
            await repairs.async_create_fix_flow(hass, issue_id, {"entry_id": "x"})
