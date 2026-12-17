"""Auto-confirm of a new period of unchanged terms (synthetic data only)."""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import UTC, date, datetime
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_CONTRACT_ID,
    CONF_SUPPLIER_ID,
    CONF_USER_TERMS,
    DOMAIN,
)
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    Component,
    Profile,
    Registry,
    Source,
)
from custom_components.alpha_ems_manager.ems.tariffs.registry_source import (
    RegistryCache,
)
from custom_components.alpha_ems_manager.ems.tariffs.terms import (
    ProfileConfirmation,
    ProfileOverrides,
    UserTerms,
    resolve,
)
from custom_components.alpha_ems_manager.ems_runtime import (
    tariff_auto_confirm as ac,
)
from custom_components.alpha_ems_manager.ems_runtime.tariff_applied import (
    last_applied,
)

SRC = Source("https://example.invalid/a", date(2026, 1, 1), None)
TODAY = datetime(2027, 2, 1, 9, 0, tzinfo=UTC)


def _comp(kind="purchase_markup", value=0.02, condition=None, confirmed=False):
    return Component(
        kind=kind,
        value=value,
        unit="eur_per_kwh",
        incl_vat=True,
        condition=condition,
        confirmed=confirmed,
        note=None,
    )


def _profile(**kw):
    base = {
        "supplier_id": "sup",
        "contract_id": "con",
        "valid_from": date(2026, 1, 1),
        "valid_to": date(2027, 1, 1),
        "version": 1,
        "source": SRC,
        "resolution": "quarter",
        "battery_double_tax": "unknown",
        "components": (_comp(), _comp("fixed_monthly", 5.0)),
        "contract_type": "dynamic",
    }
    base.update(kw)
    return Profile(**base)


OLD = _profile()
NEW = _profile(valid_from=date(2027, 1, 1), valid_to=None, version=2)


def _registry(*profiles: Profile, data_version: int = 7) -> Registry:
    return Registry(1, data_version, datetime(2026, 12, 1, tzinfo=UTC), profiles)


def _terms(kinds=("purchase_markup", "fixed_monthly"), **kw) -> UserTerms:
    # "feed_in_fee_fixed_month" is confirmed but in neither profile: it must
    # not be copied to the new period.
    conf = ProfileConfirmation(
        1,
        OLD.valid_from,
        frozenset({*kinds, "feed_in_fee_fixed_month"}),
        frozenset({"bonus"}),
    )
    return UserTerms(confirmations=(conf,), **kw)


# --- pure decision ---------------------------------------------------------


def test_same_terms_copies_only_kinds_that_still_exist():
    conf = ac.decide(NEW, OLD, _terms())
    assert conf == ProfileConfirmation(
        2, NEW.valid_from, frozenset({"purchase_markup", "fixed_monthly"}), frozenset()
    )


def test_conditions_that_still_exist_are_kept():
    bonus = _comp("feed_in_bonus", 0.01, condition="bonus")
    old = _profile(components=(_comp(), bonus))
    new = replace(NEW, components=old.components)
    conf = ac.decide(new, old, _terms())
    assert conf is not None and conf.conditions == {"bonus"}


@pytest.mark.parametrize(
    "new",
    [
        replace(NEW, components=(_comp(value=0.05), _comp("fixed_monthly", 5.0))),
        replace(NEW, components=(_comp(),)),
        replace(NEW, supplier_id="other"),
        replace(NEW, contract_id="other"),
    ],
)
def test_materially_different_or_other_supplier_is_not_confirmed(new):
    assert ac.decide(new, OLD, _terms()) is None


def test_nothing_without_previous_or_new_profile():
    assert ac.decide(NEW, None, UserTerms()) is None
    assert ac.decide(None, OLD, _terms()) is None


def test_decide_is_idempotent_and_never_goes_back_in_time():
    terms = _terms().with_confirmation(NEW, ProfileConfirmation(2, NEW.valid_from))
    assert ac.decide(NEW, OLD, terms) is None
    assert ac.decide(OLD, NEW, terms) is None


# --- entry update ----------------------------------------------------------


def _entry(hass: HomeAssistant, terms: UserTerms | None, **options):
    opts = {CONF_SUPPLIER_ID: "sup", CONF_CONTRACT_ID: "con", **options}
    if terms is not None:
        opts[CONF_USER_TERMS] = terms.to_dict()
    entry = MockConfigEntry(domain=DOMAIN, options=opts)
    entry.add_to_hass(hass)
    return entry


async def _run(hass, entry, registry):
    with patch.object(ac.dt_util, "now", return_value=TODAY):
        return await ac.async_auto_confirm(hass, entry, registry)


def _stored_terms(entry, registry):
    return UserTerms.from_dict(
        entry.options[CONF_USER_TERMS],
        registry=registry,
        supplier_id="sup",
        contract_id="con",
        today=TODAY.date(),
    )


async def test_same_terms_confirms_logs_and_records(hass, caplog):
    registry = _registry(OLD, NEW)
    entry = _entry(hass, _terms())
    assert last_applied(hass, entry.entry_id) is None
    with caplog.at_level(logging.INFO, logger=ac.__name__):
        assert await _run(hass, entry, registry)
    terms = _stored_terms(entry, registry)
    assert terms.is_confirmed(NEW)
    res = resolve(registry, terms, "sup", "con", TODAY.date())
    assert res.profile is not None and res.profile.version == 2
    assert not res.needs_confirmation
    lines = [r for r in caplog.records if r.name == ac.__name__]
    assert len(lines) == 1 and lines[0].levelno == logging.INFO
    assert "0.02" not in lines[0].getMessage()
    record = last_applied(hass, entry.entry_id)
    assert record is not None
    assert {k: v for k, v in record.items() if k != "applied_at"} == {
        "valid_from": "2027-01-01",
        "valid_to": None,
        "version": 2,
        "supplier_id": "sup",
        "contract_id": "con",
        "catalogue_data_version": 7,
        "source": "auto_confirmed",
    }
    datetime.fromisoformat(record["applied_at"])
    stored = (await RegistryCache(hass, entry.entry_id).async_load())["last_applied"]
    assert stored == record


async def test_second_run_and_restart_change_nothing(hass):
    registry = _registry(OLD, NEW)
    entry = _entry(hass, _terms())
    await _run(hass, entry, registry)
    first = last_applied(hass, entry.entry_id)
    with patch.object(hass.config_entries, "async_update_entry") as update:
        assert not await _run(hass, entry, registry)
    update.assert_not_called()
    assert last_applied(hass, entry.entry_id) == first
    # A restart: the mirror is empty and is filled from the store again.
    hass.data[DOMAIN].clear()
    assert not await _run(hass, entry, registry)
    assert last_applied(hass, entry.entry_id) == first


def _only_user_confirmed(hass, entry):
    """The record holds only the user's own confirmation, no catalogue period."""
    record = last_applied(hass, entry.entry_id)
    assert record is not None and record["source"] == "user_confirmed"
    assert "version" not in record and "valid_from" not in record
    assert record["supplier_id"] == "sup" and record["contract_id"] == "con"


async def test_materially_different_confirms_nothing(hass):
    registry = _registry(
        OLD, replace(NEW, components=(_comp(value=0.05), _comp("fixed_monthly", 5.0)))
    )
    entry = _entry(hass, _terms())
    before = dict(entry.options)
    assert not await _run(hass, entry, registry)
    assert dict(entry.options) == before
    _only_user_confirmed(hass, entry)
    res = resolve(registry, _stored_terms(entry, registry), "sup", "con", TODAY.date())
    assert res.needs_confirmation and res.profile is not None
    assert res.profile.version == 1


async def test_other_supplier_in_the_catalogue_is_ignored(hass):
    other = _profile(supplier_id="other", valid_from=NEW.valid_from, version=2)
    entry = _entry(hass, _terms())
    assert not await _run(hass, entry, _registry(OLD, other))
    _only_user_confirmed(hass, entry)


async def test_user_override_and_unconfirmed_component_stay_untouched(hass):
    terms = _terms(
        kinds=("purchase_markup",),
        profile_overrides=(
            ProfileOverrides(1, OLD.valid_from, (("purchase_markup", 0.011),)),
        ),
    )
    registry = _registry(OLD, NEW)
    entry = _entry(hass, terms)
    await _run(hass, entry, registry)
    stored = _stored_terms(entry, registry)
    assert stored.profile_overrides == terms.profile_overrides
    # fixed_monthly was never confirmed by the user: still unconfirmed.
    assert "fixed_monthly" not in stored.components_for(NEW)
    assert stored.confirmation_for(OLD) == terms.confirmation_for(OLD)


async def test_without_supplier_or_confirmed_period_nothing_happens(hass):
    entry = MockConfigEntry(domain=DOMAIN, options={})
    entry.add_to_hass(hass)
    assert not await _run(hass, entry, _registry(OLD, NEW))
    entry2 = _entry(hass, None)
    assert not await _run(hass, entry2, _registry(OLD, NEW))
    entry3 = _entry(hass, None, **{CONF_USER_TERMS: "garbage"})
    assert not await _run(hass, entry3, _registry(OLD, NEW))


async def test_last_applied_is_none_for_an_unknown_entry(hass):
    assert last_applied(hass, "nope") is None


async def test_setup_calls_auto_confirm_with_the_entry_and_a_registry(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, source_entities
) -> None:
    """The setup call site: removing the call leaves this red."""
    mock_config_entry.add_to_hass(hass)
    with patch.object(ac, "async_auto_confirm", return_value=False) as auto:
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
    auto.assert_awaited_once()
    assert auto.await_args.args[1] is mock_config_entry
    assert isinstance(auto.await_args.args[2], Registry)


# --- can_auto_confirm: the same inputs as decide ---------------------------

_FIXED_OLD = replace(OLD, contract_type="fixed")
_FIXED_NEW = replace(NEW, contract_type="fixed")


@pytest.mark.parametrize(
    ("profiles", "fallback", "terms", "expected"),
    [
        # a confirmed period followed by a same-terms one: decide applies it
        ((OLD, NEW), OLD, _terms(), True),
        ((_FIXED_OLD, _FIXED_NEW), _FIXED_OLD, _terms(), True),
        # a confirmed single profile: a later period can still follow
        ((OLD,), OLD, _terms(), True),
        # nothing confirmed: decide never answers, whatever the contract type
        ((OLD, NEW), None, UserTerms(), False),
        ((_FIXED_OLD, _FIXED_NEW), None, UserTerms(), False),
        ((OLD,), None, UserTerms(), False),
    ],
)
def test_can_auto_confirm_agrees_with_decide(profiles, fallback, terms, expected):
    registry = _registry(*profiles)
    assert ac.can_auto_confirm(registry, "sup", "con", fallback, terms) is expected
    applied = ac.decide(NEW, fallback, terms) is not None
    if expected is False:
        assert not applied  # False means decide can never apply a profile
    if applied:
        assert expected is True


def test_can_auto_confirm_is_unknown_without_inputs():
    registry = _registry(OLD, NEW)
    assert ac.can_auto_confirm(registry, "", "con", OLD, _terms()) is None
    assert ac.can_auto_confirm(registry, "sup", "", OLD, _terms()) is None
    assert ac.can_auto_confirm(registry, "sup", "con", OLD, None) is None
    assert ac.can_auto_confirm(_registry(), "sup", "con", None, UserTerms()) is None


@pytest.mark.parametrize(
    ("terms", "expected"), [(_terms(), True), (UserTerms(), False)]
)
async def test_auto_confirm_stores_the_answer_on_the_runtime_data(
    hass, terms, expected
):
    from types import SimpleNamespace

    entry = _entry(hass, terms)
    entry.runtime_data = SimpleNamespace(tariff_auto_confirm_possible="stale")
    await _run(hass, entry, _registry(OLD, NEW))
    assert entry.runtime_data.tariff_auto_confirm_possible is expected


async def test_auto_confirm_stores_unknown_without_a_contract(hass):
    from types import SimpleNamespace

    entry = _entry(hass, None, **{CONF_CONTRACT_ID: ""})
    entry.runtime_data = SimpleNamespace(tariff_auto_confirm_possible=False)
    await _run(hass, entry, _registry(OLD, NEW))
    assert entry.runtime_data.tariff_auto_confirm_possible is None
