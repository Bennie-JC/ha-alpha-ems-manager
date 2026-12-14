"""Unknown price sensors explain themselves; the tariff repair issue follows the rules.

All data is invented.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from homeassistant.helpers import issue_registry as ir

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager import sensor_provider
from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems_runtime.deprecation_notices import (
    TARIFF_RULES_ISSUE_ID,
    clear_deprecation_issues,
    sync_tariff_rules_issue,
)
from custom_components.alpha_ems_manager.sensor_provider import (
    UNAVAILABLE_REASONS,
    unavailable_reason,
)
from tests.test_price_sensors import (
    NOW,
    attrs_of,
    make_coordinator,
    state_of,
)

TRANSLATIONS = (
    Path(__file__).parent.parent / "custom_components/alpha_ems_manager/translations"
)


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch):
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: NOW)


@pytest.mark.parametrize("key", ["import_price", "export_price"])
def test_a_default_install_without_a_store_says_why(key):
    coord = make_coordinator(own_source=False)
    assert state_of(key, coord) is None
    attrs = attrs_of(key, coord)
    assert attrs["unavailable_reason"] == "own_price_source_off"
    assert (
        attrs["unavailable_reason_text"] == UNAVAILABLE_REASONS["own_price_source_off"]
    )


@pytest.mark.parametrize("key", ["import_price", "export_price"])
def test_an_empty_store_says_no_price_data(key, monkeypatch):
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.ems_runtime import registry_notice

    monkeypatch.setattr(
        registry_notice, "resolve_supplier", lambda cfg: SimpleNamespace(profile=1)
    )
    from custom_components.alpha_ems_manager import coordinator as module
    from custom_components.alpha_ems_manager.ems.tariffs.from_options import (
        options_from_config,
    )

    monkeypatch.setattr(
        module, "_runner_tariff_options", lambda cfg, *a, **k: options_from_config(cfg)
    )
    config = SimpleNamespace(
        tariff_rules_from="2027-01-01",
        energy_tax_eur_kwh=0.1,
        supplier_id="acme",
        contract_id="c",
    )
    coord = make_coordinator(market=(), config=config)
    assert state_of(key, coord) is None
    assert attrs_of(key, coord)["unavailable_reason"] == "no_price_data"


@pytest.mark.parametrize("key", ["import_price", "export_price"])
def test_an_empty_store_without_a_supplier_says_no_supplier(key):
    coord = make_coordinator(market=())
    assert attrs_of(key, coord)["unavailable_reason"] == "no_supplier"


@pytest.mark.parametrize("key", ["import_price", "export_price"])
def test_a_known_price_has_no_reason(key):
    coord = make_coordinator()
    assert state_of(key, coord) is not None
    attrs = attrs_of(key, coord)
    assert attrs["unavailable_reason"] is None
    assert attrs["unavailable_reason_text"] is None


def test_unconfirmed_tariff_rules_are_named_when_no_price_is_known():
    coord = make_coordinator(market=())
    coord.tariff_rules_missing = True
    assert unavailable_reason(coord, "import_price")["code"] == "no_tariff_rules"


def test_an_unexplained_key_has_no_reason():
    assert unavailable_reason(MagicMock(), "not_a_sensor_key") is None


def test_a_value_error_from_the_price_builder_does_not_escape(monkeypatch, caplog):
    caplog.set_level("WARNING")
    from tests.test_price_sensors import make_config, make_store

    def boom(*args, **kwargs):
        raise ValueError("invented tariff failure")

    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.coordinator.AllInPriceService.quarters",
        boom,
    )
    state = MagicMock()
    state.price_store = make_store()
    state.config = make_config()
    state.priced_quarters_error = None
    state._priced_quarters_cache = None
    assert AlphaEmsCoordinator.priced_quarters(state) == []
    assert AlphaEmsCoordinator.priced_quarters(state) == []
    assert state.priced_quarters_error == "invented tariff failure"
    # Logged once, not on every refresh.
    assert caplog.text.count("pricing failed") == 1
    assert unavailable_reason(state, "import_price")["code"] == (
        "price_calculation_failed"
    )


def test_the_tariff_issue_is_raised_and_cleared(hass):
    registry = ir.async_get(hass)
    sync_tariff_rules_issue(hass, True)
    assert registry.async_get_issue(DOMAIN, TARIFF_RULES_ISSUE_ID) is not None
    sync_tariff_rules_issue(hass, False)
    assert registry.async_get_issue(DOMAIN, TARIFF_RULES_ISSUE_ID) is None
    sync_tariff_rules_issue(hass, True)
    clear_deprecation_issues(hass, "entry")
    assert registry.async_get_issue(DOMAIN, TARIFF_RULES_ISSUE_ID) is None


def test_the_coordinator_hook_follows_the_rules_state(monkeypatch):
    from datetime import date

    seen: list[bool] = []
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.coordinator.sync_tariff_rules_issue",
        lambda hass, missing: seen.append(missing),
    )
    state = MagicMock()
    state.config.tariff_rules_from = ""
    AlphaEmsCoordinator._sync_tariff_rules_issue(state, date(2099, 6, 1))
    assert state.tariff_rules_missing is True
    state.config.tariff_rules_from = "2027-01-01"
    AlphaEmsCoordinator._sync_tariff_rules_issue(state, date(2099, 6, 1))
    assert state.tariff_rules_missing is False
    assert seen == [True, False]


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_every_reason_code_and_the_issue_have_text(lang):
    data = json.loads((TRANSLATIONS / f"{lang}.json").read_text())
    options = data["selector"]["unavailable_reason"]["options"]
    assert set(options) == set(UNAVAILABLE_REASONS)
    assert all(isinstance(t, str) and t.strip() for t in options.values())
    issue = data["issues"][TARIFF_RULES_ISSUE_ID]
    assert issue["title"].strip() and issue["description"].strip()


def test_dutch_reason_texts_are_translated_and_en_matches_the_code():
    en = json.loads((TRANSLATIONS / "en.json").read_text())
    nl = json.loads((TRANSLATIONS / "nl.json").read_text())
    en_opts = en["selector"]["unavailable_reason"]["options"]
    nl_opts = nl["selector"]["unavailable_reason"]["options"]
    assert en_opts == UNAVAILABLE_REASONS
    assert all(nl_opts[c] != en_opts[c] for c in en_opts)
    assert sensor_provider.UNAVAILABLE_REASONS is UNAVAILABLE_REASONS
