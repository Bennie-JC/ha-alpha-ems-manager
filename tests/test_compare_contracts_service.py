"""compare_contracts: read-only service with a response, plus the diagnostics block."""

from __future__ import annotations

import json
from datetime import date
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import (
    DOMAIN,
    SERVICE_COMPARE_CONTRACTS,
    SERVICE_RELEASE,
    SERVICE_TAKE_OVER,
)
from custom_components.alpha_ems_manager.contract_comparison import comparison_inputs
from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.comparison.report import DISCLAIMERS
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    Component,
    Profile,
    Registry,
    Source,
)
from custom_components.alpha_ems_manager.storage import DayRecord, interval_start_utc

N = 96
TEST_TIMEZONE = "Europe/Amsterdam"


def _registry() -> Registry:
    comp = Component("purchase_markup", 0.02, "eur_per_kwh", True, None, True, None)
    src = Source("https://example.invalid", date(2027, 1, 5), date(2027, 1, 2))
    profiles = tuple(
        Profile("demo", cid, date(2000, 1, 1), None, 1, src, "quarter", "no", (comp,))
        for cid in ("own", "other")
    )
    return Registry(1, 1, None, profiles)  # type: ignore[arg-type]


def _seed(coordinator, days=2) -> None:
    """Invented measured flows and market prices for ``days`` civil days."""
    coordinator.store.days.clear()
    coordinator.price_history.clear()
    for offset in range(days):
        day = date(2027, 2, 1 + offset)
        record = DayRecord(day=day, tz_key=TEST_TIMEZONE, interval_count=N)
        record.grid_import = [0.3] * N
        record.grid_export = [0.1] * N
        coordinator.store.days[day] = record
        for idx in range(N):
            start = interval_start_utc(day, idx, record.tz)
            coordinator.price_history[start] = 0.05 + 0.001 * (idx % 10)


def _configure(coordinator, **values) -> None:
    for key, value in values.items():
        object.__setattr__(coordinator.config, key, value)


def _select(coordinator) -> None:
    _configure(
        coordinator,
        supplier_id="demo",
        contract_id="own",
        user_terms={"confirmed_profile_version": 1},
    )


async def _report(hass: HomeAssistant, entry, registry=None):
    """The service response; the registry and date are the invented ones."""
    with (
        patch(
            "custom_components.alpha_ems_manager.services.async_load_registry",
            new=AsyncMock(return_value=registry or _registry()),
        ),
        patch("custom_components.alpha_ems_manager.services.dt_util.now") as now,
    ):
        now.return_value.date.return_value = date(2027, 3, 1)
        return await _call(hass)


async def _call(hass: HomeAssistant):
    return await hass.services.async_call(
        DOMAIN, SERVICE_COMPARE_CONTRACTS, {}, blocking=True, return_response=True
    )


async def test_service_reports_from_store_flows_and_price_history(
    hass: HomeAssistant, setup_integration
) -> None:
    """The live path: no injected hook, only data the integration holds."""
    coordinator = setup_integration.runtime_data
    _select(coordinator)
    _seed(coordinator)
    owner_before = coordinator.battery_owner.state
    out = await _report(hass, setup_integration)
    assert out["disclaimer"] == DISCLAIMERS
    assert [r["contract"] for r in out["contracts"]] == ["demo/own", "demo/other"]
    assert out["rules_reference_date"] == "2027-03-01"
    assert out["basis"]["days"] == 2
    own, other = out["contracts"]
    assert own["annual_cost_eur"]["low"] <= own["annual_cost_eur"]["high"]
    # Same invented profile values and the same household flows for every
    # contract, so the two costs agree.
    assert own["annual_cost_eur"] == other["annual_cost_eur"]
    assert coordinator.battery_owner.state == owner_before
    json.dumps(out)


async def test_quarters_without_price_or_flow_are_skipped(
    hass: HomeAssistant, setup_integration
) -> None:
    coordinator = setup_integration.runtime_data
    _seed(coordinator, days=1)
    record = next(iter(coordinator.store.days.values()))
    record.grid_import[0] = None
    del coordinator.price_history[interval_start_utc(record.day, 1, record.tz)]
    inputs = comparison_inputs(coordinator)
    assert len(inputs["market"]) == N - 2
    assert inputs["dates"] == [record.day] * (N - 2)


@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        ("none", "no_supplier_selected"),
        ("no_data", "no_flow_data"),
        ("bad_terms", "terms_invalid"),
        ("unknown_contract", "own_profile_unavailable"),
        ("bad_flows", "invalid_inputs"),
    ],
)
async def test_unavailable_reasons_in_service_and_diagnostics(
    hass: HomeAssistant,
    setup_integration,
    request: pytest.FixtureRequest,
    setup: str,
    reason: str,
) -> None:
    coordinator = setup_integration.runtime_data
    if setup == "none":
        # The 2.3 -> 2.4 migration maps the fixture's FQP entry onto a supplier.
        _configure(coordinator, supplier_id="", contract_id="")
    else:
        _select(coordinator)
        _seed(coordinator) if setup != "no_data" else None
    if setup == "no_data":
        coordinator.store.days.clear()
    if setup == "bad_terms":
        _configure(coordinator, user_terms="not a mapping")
    if setup == "unknown_contract":
        _configure(coordinator, contract_id="missing")
    if setup == "bad_flows":
        bad_day = next(iter(coordinator.store.days.values()))
        good_grid_import = bad_day.grid_import
        bad_day.grid_import = 5
        # The service only reads the store. Put the record back at teardown so
        # the unload save does not serialise the planted invalid record.
        request.addfinalizer(lambda: setattr(bad_day, "grid_import", good_grid_import))
    out = await _report(hass, setup_integration)
    assert out["contracts"] == []
    assert out["unavailable_reason"] == reason
    assert out["disclaimer"] == DISCLAIMERS
    with patch(
        "custom_components.alpha_ems_manager.diagnostics.async_load_registry",
        new=AsyncMock(return_value=_registry()),
    ):
        payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["contract_comparison"]["unavailable_reason"] == reason


async def test_diagnostics_carries_the_report_when_data_exists(
    hass: HomeAssistant, setup_integration
) -> None:
    coordinator = setup_integration.runtime_data
    _select(coordinator)
    _seed(coordinator)
    with patch(
        "custom_components.alpha_ems_manager.diagnostics.async_load_registry",
        new=AsyncMock(return_value=_registry()),
    ):
        payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert len(payload["contract_comparison"]["contracts"]) == 2


async def test_service_is_unregistered_after_last_entry_unloads(
    hass: HomeAssistant, setup_integration
) -> None:
    assert hass.services.has_service(DOMAIN, SERVICE_COMPARE_CONTRACTS)
    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    await hass.async_block_till_done()
    assert not hass.services.has_service(DOMAIN, SERVICE_COMPARE_CONTRACTS)
    assert not hass.services.has_service(DOMAIN, SERVICE_TAKE_OVER)
    assert not hass.services.has_service(DOMAIN, SERVICE_RELEASE)


async def test_tax_reduction_options_change_only_a_set_comparison(
    hass: HomeAssistant, setup_integration
) -> None:
    """Empty amount, empty date or absent keys equal today; a set value differs."""
    coordinator = setup_integration.runtime_data
    _select(coordinator)
    _seed(coordinator)
    baseline = (await _report(hass, setup_integration))["contracts"]
    for values in (
        {"tax_reduction_eur_year": "", "tax_reduction_from": ""},
        {"tax_reduction_eur_year": "", "tax_reduction_from": "2027-01-01"},
        {"tax_reduction_eur_year": "900", "tax_reduction_from": ""},
    ):
        _configure(coordinator, **values)
        assert (await _report(hass, setup_integration))["contracts"] == baseline
    _configure(
        coordinator, tax_reduction_eur_year="900", tax_reduction_from="2027-01-01"
    )
    changed = (await _report(hass, setup_integration))["contracts"]
    assert changed != baseline


def _bonus_registry() -> Registry:
    """Both contracts carry a feed-in bonus that only counts once confirmed."""
    comps = (
        Component("purchase_markup", 0.02, "eur_per_kwh", True, None, True, None),
        Component("feed_in_bonus", 0.05, "eur_per_kwh", True, "slim", True, None),
    )
    src = Source("https://example.invalid", date(2027, 1, 5), date(2027, 1, 2))
    profiles = tuple(
        Profile("demo", cid, date(2000, 1, 1), None, 1, src, "quarter", "no", comps)
        for cid in ("own", "other")
    )
    return Registry(1, 1, None, profiles)  # type: ignore[arg-type]


async def test_comparison_counts_only_conditions_confirmed_for_the_own_profile(
    hass: HomeAssistant, setup_integration
) -> None:
    """Call site: the own profile's confirmed conditions reach the report."""
    coordinator = setup_integration.runtime_data
    _seed(coordinator)
    _select(coordinator)
    plain = await _report(hass, setup_integration, _bonus_registry())
    confirmation = {
        "version": 1,
        "valid_from": "2000-01-01",
        "components": [],
        "conditions": ["slim"],
    }
    _configure(
        coordinator,
        user_terms={"confirmations": [confirmation]},
    )
    confirmed = await _report(hass, setup_integration, _bonus_registry())
    assert (
        confirmed["contracts"][1]["annual_cost_eur"]
        != plain["contracts"][1]["annual_cost_eur"]
    )
    # a confirmation of another profile (valid_from) confirms nothing here
    other = {**confirmation, "valid_from": "2027-01-01"}
    _configure(coordinator, user_terms={"confirmations": [other]})
    unrelated = await _report(hass, setup_integration, _bonus_registry())
    # #3434: every blocking kind is catalogue-confirmed, so the profile resolves
    # as confirmed without a user confirmation and the report is not flagged
    # indicative (the key is absent, as in ``plain``). The conditional bonus
    # still counts only for a confirmed condition: the costs equal ``plain``.
    assert "own_unconfirmed" not in unrelated
    assert (
        unrelated["contracts"][1]["annual_cost_eur"]
        == plain["contracts"][1]["annual_cost_eur"]
    )
    assert "own_unconfirmed" not in plain


def _unconfirmed_registry(*components: Component) -> Registry:
    src = Source("https://example.invalid", date(2027, 1, 5), date(2027, 1, 2))
    confirmed = Component(
        "purchase_markup", 0.02, "eur_per_kwh", True, None, True, None
    )
    profiles = (
        Profile(
            "demo", "own", date(2000, 1, 1), None, 1, src, "quarter", "no", components
        ),
        Profile(
            "demo",
            "other",
            date(2000, 1, 1),
            None,
            1,
            src,
            "quarter",
            "no",
            (confirmed,),
        ),
    )
    return Registry(1, 1, None, profiles)  # type: ignore[arg-type]


def _unconfirmed_setup(coordinator) -> None:
    _select(coordinator)
    _configure(coordinator, user_terms={})
    _seed(coordinator)


async def test_unconfirmed_version_gives_an_indicative_flagged_report(
    hass: HomeAssistant, setup_integration
) -> None:
    coordinator = setup_integration.runtime_data
    _unconfirmed_setup(coordinator)
    # #3434: a profile whose blocking kinds are all unconditionally confirmed in
    # the catalogue now resolves as confirmed and is never flagged. The indicative
    # report therefore needs a blocking kind that the catalogue does not settle
    # (a confirmed value behind a condition) next to the unconfirmed fixed fee.
    registry = _unconfirmed_registry(
        Component("purchase_markup", 0.02, "eur_per_kwh", True, None, True, None),
        Component("feed_in_fee_per_kwh", 0.0, "eur_per_kwh", True, "slim", True, None),
        Component("fixed_monthly", 5.0, "eur_per_month", True, None, False, None),
    )
    out = await _report(hass, setup_integration, registry)
    assert [r["contract"] for r in out["contracts"]] == ["demo/own", "demo/other"]
    assert out["own_unconfirmed"] == {
        "reason": "supplier_profile_unconfirmed",
        "kinds": ["fixed_monthly"],
    }
    assert out["basis"]["note"] == "indicative: supplier terms not confirmed"
    assert "unavailable_reason" not in out
    # The unconfirmed fixed monthly amount is counted, not dropped as 0.
    own, other = out["contracts"]
    assert own["annual_cost_eur"]["low"] > other["annual_cost_eur"]["low"]


@pytest.mark.parametrize(
    ("component", "kinds"),
    [
        (
            Component(
                "fixed_monthly",
                None,
                "eur_per_month",
                True,
                None,
                False,
                None,
                "missing",
            ),
            ["fixed_monthly"],
        ),
        (
            Component("purchase_markup", 0.02, "eur_per_kwh", True, None, False, None),
            ["purchase_markup"],
        ),
    ],
)
async def test_unconfirmed_version_with_unknown_kind_gives_no_total(
    hass: HomeAssistant, setup_integration, component: Component, kinds: list[str]
) -> None:
    coordinator = setup_integration.runtime_data
    _unconfirmed_setup(coordinator)
    out = await _report(hass, setup_integration, _unconfirmed_registry(component))
    assert out["contracts"] == []
    assert out["unavailable_reason"] == "supplier_profile_unconfirmed"
    assert out["unknown_kinds"] == kinds
    assert "own_unconfirmed" not in out


def _competitor_registry(*other: Component) -> Registry:
    src = Source("https://example.invalid", date(2027, 1, 5), date(2027, 1, 2))
    own_comp = Component("purchase_markup", 0.02, "eur_per_kwh", True, None, True, None)
    return Registry(
        1,
        1,
        None,
        (
            Profile(
                "demo",
                "own",
                date(2000, 1, 1),
                None,
                1,
                src,
                "quarter",
                "no",
                (own_comp,),
            ),
            Profile(
                "demo",
                "other",
                date(2000, 1, 1),
                None,
                1,
                src,
                "quarter",
                "no",
                other,
            ),
        ),
    )  # type: ignore[arg-type]


async def test_competitor_rows_flag_unconfirmed_components(
    hass: HomeAssistant, setup_integration
) -> None:
    coordinator = setup_integration.runtime_data
    _select(coordinator)
    _configure(coordinator, user_terms={})
    _seed(coordinator)
    markup = Component("purchase_markup", 0.02, "eur_per_kwh", True, None, True, None)
    fee = Component("fixed_monthly", 5.0, "eur_per_month", True, None, False, None)
    bad_markup = Component(
        "purchase_markup", 0.02, "eur_per_kwh", True, None, False, None
    )

    plain = await _report(hass, setup_integration, _competitor_registry(markup))
    own, other = plain["contracts"]
    assert other["indicative"] is False
    assert other["unconfirmed_components"] == []
    assert "indicative" not in own
    assert "unconfirmed_components" not in own
    assert "own_unconfirmed" not in plain

    registry = _competitor_registry(fee, markup, bad_markup)
    flagged = await _report(hass, setup_integration, registry)
    other = flagged["contracts"][1]
    assert other["indicative"] is True
    assert other["unconfirmed_components"] == ["fixed_monthly", "purchase_markup"]
    assert "own_unconfirmed" not in flagged

    # pricing is identical to a run without the flag helper
    with patch(
        "custom_components.alpha_ems_manager.contract_comparison._unconfirmed_kinds",
        return_value=(),
    ):
        base = await _report(hass, setup_integration, registry)
    base_other = base["contracts"][1]
    assert base_other["indicative"] is False
    for key in ("annual_cost_eur", "components"):
        assert other[key] == base_other[key]
    assert flagged["contracts"][0] == base["contracts"][0]
